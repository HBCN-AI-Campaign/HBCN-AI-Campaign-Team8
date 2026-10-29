"""Offline contract tests for the authorized SDK-first initial review flow."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import models
from app.database import Base
from app.business_review.c1 import C1Client, Question, decide, _consistent_group_result, _evidence_refs_supported
from app.business_review.c1_rule_review import _jev_state, _sdk_state, _source_rule, review_rules
from app.business_review.c1_workflow import run_c1
from app.business_review.service import create_review_run, input_fingerprint, _has_complete_source_location
from app.business_review.verifications import field_decisions
from app.business_review.completion_gate import blocking_reason
from app.business_review.report import render_business_review_report
from app.rule_engine.runner import run_all


def doc(kind, value):
    return SimpleNamespace(doc_code=kind, type_code=kind, pdf_file=None, field_sources={},
        field_verifications=[], fields={'amount': None, 'currency': 'CNY', '_parsing': {
            'document_errors': ['ONE_PAGE_FAILED'], 'unresolved_fields': ['amount'], 'fields': {
                'amount': {'status': 'conflict', 'final_value': None, 'machine': {
                    'effective_value': value, 'value_origin': 'ai', 'verification_status': 'conflict',
                    'confidence': .2, 'issues': ['CONFLICTING_VALUES'], 'reminder': ['check original'],
                    'source': {'page': 1}, 'reason': 'SDK selected from actual source'}}}}})


def task(documents=()):
    return SimpleNamespace(id=1, task_code='SDK-SYNTHETIC', borrower='synthetic',
        drawdown_currency='CNY', drawdown_amount='100', documents=list(documents))


class SDKRouteTests(unittest.TestCase):
    def assertEvidenceDoubt(self, row):
        self.assertEqual(row['status'], 'needs_review')
        self.assertNotIn('service_error', row)
        self.assertEqual(row['trace'][-1]['analysis_issue'], 'unsupported_evidence')
        self.assertIn('待核实', row['reason'])

    @staticmethod
    def grounded_jev_state():
        return json.dumps({'documents': [{'doc_code': 'DOC-1', 'fields': {'amount': '100'},
            'sources': {'amount': {'page': 1, 'text': 'Amount due: USD 100.00'}}}]})

    def client(self, handler):
        client = C1Client('https://jev.test/v1', 'synthetic', '', '', transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        return client

    def test_raw_completion_cause_is_context_and_does_not_gate_ai_initial_results(self):
        for state in ('pass', 'needs_review'):
            with self.subTest(state=state):
                finding = {'rule_id': 'SUPPORTING__AMOUNT', 'raw_status': 'warn',
                    'status': 'needs_review', 'why': '原金额材料不完整',
                    'automation_blocked': False, 'completion_cause': 'required_evidence_missing'}
                output = {'items': {'SUPPORTING__AMOUNT': {
                    'status': state, 'reason': '缺少必需：此处仅验证中文不控制状态'}}}
                with patch('app.business_review.c1_rule_review.decide', return_value=output) as decide_ai:
                    review_rules(task(), [finding], None)
                decide_ai.assert_called_once()
                self.assertEqual(finding['status'], state)
                self.assertEqual(finding['rule_result_before_c1']['completion_cause'],
                                 'required_evidence_missing')
                self.assertIsNone(finding['completion_cause'])
                self.assertIsNone(blocking_reason(finding))
                self.assertEqual(finding['requires_resolution'], state == 'needs_review')

    def test_conflicting_absence_metadata_reaches_sdk_without_rewriting_missing_result(self):
        rid = 'SUPPORTING__AMOUNT'
        document = doc('WAYBILL', None)
        machine = document.fields['_parsing']['fields']['amount']['machine']
        machine.update(value=None, status='needs_review', absence_kind='unknown', required=False,
                       issues=['RULE_FIELD_NOT_INSTANTIATED'], reason='原文运单未载货值金额',
                       reminder='核对原件，不从别的文件补金额')
        document.fields['_rule_fields'] = {'amount': {
            'value': None, 'effective_value': None, 'required': False, 'status': 'missing',
            'verification_status': 'missing', 'absence_kind': 'not_present',
            'reason': '字段表注明文件中不存在', 'issues': ['RULE_FIELD_EMPTY'],
            'source_field_keys': ['amount'], 'extension': {'keep': 'original'}}}
        original_fields = copy.deepcopy(document.fields)
        findings = [{'rule_id': rid, 'status': 'needs_review', 'raw_status': 'warn',
                     'why': '运单金额未决', 'automation_blocked': False}]
        answer = {'items': [{'id': rid, 'status': 'needs_review', 'reason': '保留缺失分类冲突'}],
                  'model_trace': [], 'error': None}
        client = self.client(lambda request: httpx.Response(400))
        with patch('app.business_review.c1.run_business_analysis', return_value=answer) as sdk:
            result = review_rules(task([document]), findings, client)
        sdk.assert_called_once()
        payload = sdk.call_args.args[1]
        received = payload['documents'][0]
        self.assertEqual(received['_rule_fields'], original_fields['_rule_fields'])
        for key in ('value', 'effective_value', 'status', 'verification_status', 'absence_kind',
                    'required', 'issues', 'reason', 'reminder'):
            self.assertEqual(received['machine_fields']['amount'][key], machine[key])
        self.assertIsNone(received['fields']['amount'])
        self.assertIn('不是批准闸门', payload['field_metadata_context'])
        self.assertEqual(document.fields, original_fields)
        self.assertEqual(result['items'][rid]['status'], 'needs_review')
        self.assertEqual(findings[0]['status'], 'needs_review')
        self.assertEqual(findings[0]['raw_status'], 'warn')
        self.assertEqual(findings[0]['rule_result_before_c1']['why'], '运单金额未决')
        self.assertEqual(payload['rules'][0]['source_definition'],
                         _source_rule(rid)['source_definition'])

    def test_rule_metadata_only_field_is_retained_in_sdk_projection(self):
        metadata = {'amount': {'value': None, 'required': False, 'status': 'missing',
                              'reason': '未实例化', 'issues': ['RULE_FIELD_NOT_INSTANTIATED']}}
        base = {'documents': [{'doc_code': 'WAYBILL', 'fields': {}, 'machine_fields': {},
                               '_rule_fields': metadata}]}
        rules = [{'rule_id': 'SUPPORTING__AMOUNT'}]
        projected = json.loads(_sdk_state(base, [], rules))
        self.assertEqual(projected['documents'][0]['_rule_fields'], metadata)
        self.assertEqual(projected['documents'][0]['fields'], {})

    def test_existing_jev_boundary_values_need_no_sdk(self):
        for p in (.05, .10, .90, .95):
            with self.subTest(p=p), patch('app.business_review.c1.run_business_analysis') as sdk:
                client = self.client(lambda request: httpx.Response(200,json={'answers': {'r': {'noul': p}}}))
                row = decide(self.grounded_jev_state(), [Question('r','condition')], client)['items']['r']
                self.assertEqual(row['status'], 'pass' if p >= .9 else 'fail')
                self.assertEqual(row['route'], 'jev')
                self.assertEqual(row['evidence_refs'], [{'doc_code': 'DOC-1', 'field_key': 'amount',
                    'page': 1, 'text': 'Amount due: USD 100.00'}])
                self.assertIn('未返回逐条文字解释', row['reminder'][0])
                sdk.assert_not_called()

    def test_jev_extreme_without_source_uses_existing_sdk_and_cannot_invent_pass(self):
        for p in (.05, .95):
            for source in ({}, {'page': 1, 'bbox': [1, 2, 3, 4]},
                           {'page': 0, 'text': 'Amount due: USD 100.00'}):
                with self.subTest(p=p, source=source):
                    state = json.dumps({'documents': [{'doc_code': 'DOC-1', 'fields': {'amount': '100'},
                        'sources': {'amount': source}}]})
                    client = self.client(lambda request: httpx.Response(200,
                        json={'answers': {'r': {'noul': p}}}))
                    with patch('app.business_review.c1.run_business_analysis', return_value={
                            'items': [{'id': 'r', 'status': 'pass', 'reason': 'unsupported',
                                       'evidence_refs': []}]}) as sdk:
                        row = decide(state, [Question('r', 'condition')], client)['items']['r']
                    sdk.assert_called_once()
                    self.assertEqual(row['route'], 'llm_fallback')
                    self.assertEqual(row['route_reason'], 'jev_missing_source_evidence')
                    self.assertEqual(row['p_jev'], p)
                    self.assertEqual(row['status'], 'needs_review')
                    self.assertEvidenceDoubt(row)

    def test_jev_references_only_sources_actually_sent_in_compact_request(self):
        state = self.grounded_jev_state()
        client = self.client(lambda request: httpx.Response(200, json={'answers': {'r': {'noul': .95}}}))
        compact = _jev_state(json.loads(state), [Question('r', 'condition')])
        with patch('app.business_review.c1.run_business_analysis') as sdk:
            row = decide(state, [Question('r', 'condition')], client, jev_state=compact)['items']['r']
        sdk.assert_not_called()
        self.assertEqual(row['evidence_refs'][0]['text'], 'Amount due: USD 100.00')
        with patch('app.business_review.c1.run_business_analysis', return_value={
                'items': [{'id': 'r', 'status': 'needs_review', 'reason': 'Source missing'}]}) as sdk:
            row = decide(state, [Question('r', 'condition')], client, jev_state='{}')['items']['r']
        sdk.assert_called_once()
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['evidence_refs'], [])

    def test_all_jev_errors_and_middle_probabilities_use_sdk(self):
        cases = [httpx.Response(400), httpx.Response(200,content=b'bad json'),
                 httpx.Response(200,json={}), httpx.Response(200,json={'answers': {'r': {'noul': True}}}),
                 httpx.Response(200,json={'answers': {'r': {'noul': 1.1}}}),
                 httpx.Response(200,json={'answers': {'r': {'noul': .5}}}),
                 httpx.ReadTimeout('private endpoint'), httpx.ConnectTimeout('private endpoint'),
                 httpx.ConnectError('private endpoint'), httpx.ReadError('connection closed')]
        for response in cases:
            with self.subTest(response=str(response)):
                def respond(request):
                    if isinstance(response,Exception): raise response
                    return response
                client = self.client(respond)
                result = {'items':[dict(id='r',status='fail',confidence=.7,reason='independent SDK decision',
                    reminder=['verify later'], evidence_refs=[])], 'model_trace':[{'provider':'opencode_sdk'}], 'error':None}
                with patch('app.business_review.c1.run_business_analysis',return_value=result) as sdk:
                    row=decide('{"task_id":1,"task_version":"v1"}',[Question('r','condition')],client)['items']['r']
                sdk.assert_called_once()
                self.assertEqual(sdk.call_args.args[0],'rule_review')
                self.assertEqual(sdk.call_args.args[1]['task_version'],'v1')
                self.assertEqual(row['status'],'needs_review')
                self.assertEvidenceDoubt(row)
                self.assertIn('verify later', row['reminder'])
                self.assertEqual(row['trace'][-2]['provider'],'opencode_sdk')

    def test_jev_execution_has_no_read_deadline_but_transport_failures_are_bounded(self):
        observed=[]
        def respond(request):
            observed.append(request.extensions['timeout'])
            return httpx.Response(200,json={'answers':{'r':{'noul':.95}}})
        client=self.client(respond)
        with patch('app.business_review.c1.run_business_analysis') as sdk:
            row=decide(self.grounded_jev_state(),[Question('r','condition')],client)['items']['r']
        self.assertIsNone(observed[0]['read'])
        for phase in ('connect','write','pool'):
            self.assertGreater(observed[0][phase],0)
        self.assertIsNone(row['trace'][0]['read_timeout_seconds'])
        self.assertEqual(row['route'],'jev')
        sdk.assert_not_called()

    def test_compact_jev_state_keeps_evidence_and_sdk_receives_compact_state(self):
        rid = 'DRAWDOWN_VS_FACILITY_LETTER__AMOUNT'
        seen = {}
        def respond(request):
            seen['jev'] = json.loads(request.content)
            return httpx.Response(200, json={'answers': {rid: {'noul': .5}}})
        full = json.dumps({'task_id': 1, 'task_version': 'v1',
            'documents': [{'doc_code': 'DOC-1', 'fields': {'amount': '100', 'unrelated': 'z' * 10000},
                           'machine_fields': {'amount': {'evidence_refs': [{'page': 2, 'bbox': [1, 2, 3, 4]}],
                                                         'candidates': [{'raw_value': '100'}]}}}],
            'rules': [{'rule_id': rid, 'source_definition': {'large': 'x' * 5000}}]})
        compact = json.dumps({'task_id': 1, 'task_version': 'v1',
            'documents': [{'doc_code': 'DOC-1', 'fields': {'amount': {'value': '100',
                'source': {'page': 2, 'bbox': [1, 2, 3, 4]}}}}], 'rule_ids': ['r']})
        client = self.client(respond)
        sdk_result = {'items': [{'id': rid, 'status': 'pass', 'confidence': .8,
            'reason': 'sdk', 'evidence_refs': []}], 'model_trace': [], 'error': None}
        sdk_state = json.dumps({'task_id': 1, 'task_version': 'v1',
            'documents': [{'doc_code': 'DOC-1', 'type_code': 'DRAWDOWN_INSTRUCTION',
                'fields': {'amount': {'value': '100', 'verification_status': 'needs_review',
                    'source': {'page': 2, 'bbox': [1, 2, 3, 4]}}}}],
            'rules': [{'rule_id': rid, 'source_definition': {'large': 'x' * 5000}}]})
        with patch('app.business_review.c1.run_business_analysis', return_value=sdk_result) as sdk:
            row = decide(full, [Question(rid, 'condition')], client, jev_state=compact,
                         sdk_state=sdk_state)['items'][rid]
        body = seen['jev']
        self.assertLess(len(json.dumps(body, ensure_ascii=False)), len(full))
        self.assertEqual(body['state'], compact)
        self.assertIn('DOC-1', body['state'])
        self.assertIn('amount', body['state'])
        self.assertIn('bbox', body['state'])
        sdk.assert_called_once()
        sdk_payload = sdk.call_args.args[1]
        self.assertEqual(sdk_payload['task_version'], 'v1')
        self.assertIn('source_definition', sdk_payload['rules'][0])
        self.assertEqual(sdk_payload['documents'][0]['doc_code'], 'DOC-1')
        self.assertNotIn('machine_fields', sdk_payload['documents'][0])
        self.assertLess(len(json.dumps(sdk_payload, ensure_ascii=False)), len(full))
        self.assertEqual(row['status'], 'needs_review')
        self.assertEvidenceDoubt(row)

    def test_sdk_unknown_or_transaction_batch_keeps_full_context(self):
        base = {'task_id': 7, 'task_version': 'v1', 'documents': [
            {'doc_code': 'FOL-1', 'type_code': 'FACILITY_LETTER', 'fields': {'facility': 'F', 'rate': '5%'}},
            {'doc_code': 'GOODS-1', 'type_code': 'COMMERCIAL_CONTRACT', 'fields': {'goods': 'steel'}},
            {'doc_code': 'ACCOUNT-1', 'type_code': 'PAYMENT_INSTRUCTION', 'fields': {'account': 'A'}}]}
        rules = [{'rule_id': 'UNKNOWN_CHECK', 'source_definition': {'text': 'retain'}}]
        context = json.loads(_sdk_state(base, [Question(rules[0]['rule_id'], 'condition')], rules))
        self.assertEqual(context['documents'], base['documents'])
        self.assertEqual(context['rules'], rules)

    def test_jev_omits_only_identical_working_values_without_mutating_sdk_input(self):
        proof = {'page': 2, 'bbox': [.1, .2, .3, .4]}
        candidate = {'raw_value': 'alternate', 'issues': ['CONFLICTING_VALUES']}
        values = {'nested': [{'clause': 'original', 'amount': None}],
                  'null': None, 'missing_working': 'current', 'changed': 'old',
                  'cleared': 'old', 'typed': {'flag': True}, 'ordered': [1, 2]}
        base = {'task_id': 7, 'task_version': 'v1', 'documents': [{
            'doc_code': 'DOC-1', 'type_code': 'FACILITY_LETTER', 'fields': values,
            'field_decisions': {key: {'working_value': value, 'verification_status': 'conflict',
                                     'issues': ['CONFLICTING_VALUES']}
                                for key, value in values.items() if key != 'missing_working'},
            'sources': {'nested': proof}, 'machine_fields': {
                'nested': {'evidence': [proof], 'candidates': [candidate]}},
            'document_errors': ['PAGE_FAILED']}]}
        decisions = base['documents'][0]['field_decisions']
        decisions['changed']['working_value'] = 'new'
        decisions['cleared']['working_value'] = None
        decisions['typed']['working_value'] = {'flag': 1}
        decisions['ordered']['working_value'] = [2, 1]
        before = copy.deepcopy(base)
        questions = [Question('first', 'condition'), Question('second', 'condition')]
        sdk_before = _sdk_state(base, questions, [{'rule_id': 'UNKNOWN'}])
        compact = json.loads(_jev_state(base, questions))
        fields = compact['documents'][0]['fields']
        for key in ('nested', 'null', 'missing_working'):
            self.assertNotIn('working_value', fields[key])
            self.assertEqual(fields[key]['value'], values[key])
        for key in ('changed', 'cleared', 'typed', 'ordered'):
            self.assertIn('working_value', fields[key])
            self.assertEqual(fields[key]['working_value'], decisions[key]['working_value'])
        self.assertEqual(fields['nested']['source'], proof)
        self.assertEqual(fields['nested']['issues'], ['CONFLICTING_VALUES'])
        self.assertEqual(fields['nested']['verification_status'], 'conflict')
        self.assertEqual(compact['documents'][0]['machine_fields']['nested']['candidates'], [candidate])
        self.assertEqual(compact['documents'][0]['document_errors'], ['PAGE_FAILED'])
        self.assertEqual(compact['rule_ids'], ['first', 'second'])
        self.assertEqual(base, before)
        self.assertEqual(_sdk_state(base, questions, [{'rule_id': 'UNKNOWN'}]), sdk_before)

    def test_review_context_compaction_reduces_full_document_payload(self):
        large = {'raw_value': '100', 'normalized_value': '100', 'scope': 'document',
                 'evidence': {'quote': 'x' * 2000, 'page': 2}, 'issues': []}
        base = {'task_id': 1, 'task_version': 'v1', 'documents': [{
            'doc_code': 'DOC-1', 'type_code': 'PAYMENT_INSTRUCTION', 'fields': {'amount': '100'},
            'field_decisions': {'amount': {'working_value': '100', 'verification_status': 'conflict',
                'issues': ['CONFLICTING_VALUES']}}, 'sources': {'amount': {'page': 2, 'bbox': [1, 2, 3, 4]}},
            'machine_fields': {'amount': {'evidence': [large] * 10, 'candidates': [large] * 10}},
            'document_errors': []}],
        }
        compact = _jev_state(base, [Question('r', 'condition')])
        full = json.dumps({**base, 'rules': [{'rule_id': 'r', 'source_definition': {'text': 'x' * 3000}}]},
                          ensure_ascii=False, default=str)
        self.assertLess(len(compact), len(full) / 4)
        self.assertIn('DOC-1', compact)
        self.assertIn('amount', compact)
        self.assertIn('bbox', compact)

    def test_sdk_context_keeps_all_document_dependencies_and_evidence(self):
        base = {'task_id': 6, 'task_version': 'v1', 'documents': [
            {'doc_code': 'FOL-1', 'type_code': 'FACILITY_LETTER',
             'fields': {'facility': None, 'borrower': None, 'unrelated': 'drop'},
             'field_decisions': {'facility': {'verification_status': 'conflict', 'issues': ['CONFLICTING_VALUES']}},
             'sources': {'facility': {'page': 3, 'bbox': [.1, .2, .3, .4], 'text': 'Facility clause'}},
             'machine_fields': {'facility': {'verification_status': 'conflict',
                 'evidence': [{'page': 3, 'bbox': [.1, .2, .3, .4], 'text': 'Facility clause'}],
                 'candidates': [{'raw_value': 'Facility A', 'issues': ['CONFLICTING_VALUES']}]}},
             'document_errors': []},
            {'doc_code': 'WAYBILL-1', 'type_code': 'WAYBILL',
             'fields': {'amount': 'drop'}, 'field_decisions': {}, 'sources': {},
             'machine_fields': {}, 'document_errors': []}]}
        compact = json.loads(_sdk_state(base, [Question('FACILITY_APPLICABILITY', 'condition')],
                                        [{'rule_id': 'FACILITY_APPLICABILITY', 'source_definition': {'x': 'y'}}]))
        self.assertEqual([d['doc_code'] for d in compact['documents']], ['FOL-1', 'WAYBILL-1'])
        self.assertIn('facility', compact['documents'][0]['fields'])
        self.assertIn('unrelated', compact['documents'][0]['fields'])
        self.assertEqual(compact['documents'][0]['machine_fields']['facility']['verification_status'], 'conflict')
        self.assertEqual(compact['documents'][0]['machine_fields']['facility']['evidence'][0]['page'], 3)
        self.assertEqual(compact['documents'][0]['machine_fields']['facility']['evidence'][0]['bbox'], [.1, .2, .3, .4])
        self.assertEqual(compact['rules'][0]['rule_id'], 'FACILITY_APPLICABILITY')

    def test_sdk_eight_rules_across_seven_batches_preserve_evidence(self):
        rule_ids = ['FACILITY_APPLICABILITY', 'DRAWDOWN_VS_FACILITY_LETTER__CURRENCY',
                    'DRAWDOWN_VS_FACILITY_LETTER__AMOUNT', 'DRAWDOWN_VS_FACILITY_LETTER__BRANCH',
                    'DRAWDOWN_VS_FACILITY_LETTER__TRANCHE', 'DRAWDOWN_VS_FACILITY_LETTER__PURPOSE',
                    'DRAWDOWN_VS_PAYMENT__AMOUNT', 'DRAWDOWN_VS_PAYMENT__ACCOUNT']
        keys = ['facility', 'currency', 'amount', 'branch', 'tranche', 'purpose', 'account']
        evidence = {'page': 2, 'bbox': [1, 2, 3, 4], 'text': 'original', 'extension': 'retain'}
        machine = {'verification_status': 'conflict', 'evidence': [evidence],
                   'candidates': [{'raw_value': 'A', 'evidence': [evidence]},
                                  {'raw_value': 'B', 'issues': ['CONFLICTING_VALUES']}]}
        base = {'task_id': 1, 'task_version': 'v1', 'documents': [{
            'doc_code': 'DOC-1', 'fields': {**dict.fromkeys(keys, 'value'), 'unrelated': 'z' * 20000},
            'sources': dict.fromkeys(keys, evidence),
            'field_decisions': {key: {'verification_status': 'conflict', 'value_origin': 'ai'} for key in keys},
            'machine_fields': {key: copy.deepcopy(machine) for key in keys},
            'document_errors': ['PAGE_FAILED']} ]}
        rules = [{'rule_id': rid, 'source_definition': {'original_rule': rid},
                  'source_mapping_rows': [{'source_row': i}]} for i, rid in enumerate(rule_ids)]
        batches = [[rules[(offset + index) % len(rules)] for index in range(size)]
                   for offset, size in enumerate([6, 6, 6, 6, 6, 6, 3])]
        self.assertEqual([len(batch) for batch in batches], [6, 6, 6, 6, 6, 6, 3])
        self.assertEqual({rule['rule_id'] for batch in batches for rule in batch}, set(rule_ids))
        original = copy.deepcopy(base)
        for batch in batches:
            with self.subTest(rules=[rule['rule_id'] for rule in batch]):
                compact = _sdk_state(base, [], batch)
                context = json.loads(compact)
                self.assertEqual(context, {**base, 'rules': batch})
                self.assertEqual(context['rules'], batch)
                document = context['documents'][0]
                self.assertEqual(document['document_errors'], ['PAGE_FAILED'])
                for key, field in document['fields'].items():
                    self.assertEqual(field, base['documents'][0]['fields'][key])
                    if key in keys:
                        self.assertEqual(document['sources'][key], evidence)
                        self.assertEqual(document['field_decisions'][key]['verification_status'], 'conflict')
                        self.assertEqual(document['machine_fields'][key], machine)
        self.assertEqual(base, original)
        # One unresolved rule retains the whole batch, even beside a known rule.
        mixed = [rules[0], {'rule_id': 'UNKNOWN_CHECK'}]
        self.assertEqual(json.loads(_sdk_state(base, [], mixed)), {**base, 'rules': mixed})

    def test_llm_opposite_to_jev_is_effective_without_vote_or_glm(self):
        client=self.client(lambda request:httpx.Response(200,json={'answers':{'r':{'noul':.8}}}))
        with patch('app.business_review.c1.run_business_analysis',return_value={'items':[
            {'id':'r','status':'fail','reason':'actual mismatch','confidence':.4}], 'model_trace':[], 'error':None}) as sdk:
            row=decide('{}',[Question('r','condition')],client)['items']['r']
        self.assertEqual(row['status'],'needs_review')
        self.assertEvidenceDoubt(row)
        self.assertEqual(row['route'],'llm_middle')
        self.assertEqual(len(client.calls),2)
        sdk.assert_called_once()

    def test_bad_or_missing_sdk_item_is_isolated(self):
        client=self.client(lambda request:httpx.Response(400))
        with patch('app.business_review.c1.run_business_analysis',return_value={'items':[
            {'id':'good','status':'not_applicable','reason':'not required','confidence':None},
            {'id':'bad','status':'pass','confidence':True}], 'error':None}):
            rows=decide('{}',[Question(x,'condition') for x in ['good','bad','missing']],client)['items']
        self.assertEqual(rows['good']['status'],'needs_review')
        self.assertEvidenceDoubt(rows['good'])
        self.assertEqual(rows['bad']['status'],'needs_review')
        self.assertEqual(rows['missing']['status'],'needs_review')

    def test_sdk_pass_requires_a_quote_bound_to_actual_source_evidence(self):
        source_doc = {'doc_code': 'DOC-1', 'fields': {'amount': '100'}, 'sources': {},
            'machine_fields': {'amount': {'evidence': [{'page': 1, 'text': 'Amount due: USD 100.00'}]}}}
        evidence = [{'doc_code': 'DOC-1', 'page': 1, 'text': 'Amount due: USD 100.00'}]
        self.assertTrue(_evidence_refs_supported(evidence, [source_doc]))
        self.assertFalse(_evidence_refs_supported([], [source_doc]))
        self.assertFalse(_evidence_refs_supported([
            {'doc_code': 'DOC-1', 'page': 1, 'text': 'Amount due: USD 900.00'}], [source_doc]))
        self.assertFalse(_evidence_refs_supported([
            {'doc_code': 'DOC-1', 'page': 2, 'text': 'Amount due: USD 100.00'}], [source_doc]))
        self.assertFalse(_evidence_refs_supported([
            {'doc_code': 'OTHER', 'page': 1, 'text': 'Amount due: USD 100.00'}], [source_doc]))

    def test_unsupported_sdk_pass_is_downgraded_but_matching_source_quote_is_kept(self):
        state = json.dumps({'documents': [{'doc_code': 'DOC-1', 'fields': {}, 'sources': {},
            'machine_fields': {'amount': {'evidence': [{'page': 1, 'text': 'Amount due: USD 100.00'}]}}}]})
        client = self.client(lambda request: httpx.Response(200, json={'answers': {'r': {'noul': .5}}}))
        for refs, expected in [([], 'needs_review'),
            ([{'doc_code': 'DOC-1', 'page': 1, 'text': 'Amount due: USD 900.00'}], 'needs_review'),
            ([{'doc_code': 'DOC-1', 'page': 1, 'text': 'Amount due: USD 100.00'}], 'pass')]:
            response = {'items': [{'id': 'r', 'status': 'pass', 'reason': 'Amount matches',
                'confidence': .99, 'evidence_refs': refs}], 'model_trace': [], 'error': None}
            with patch('app.business_review.c1.run_business_analysis', return_value=response):
                row = decide(state, [Question('r', 'amounts match')], client)['items']['r']
            self.assertEqual(row['status'], expected)
            if expected == 'needs_review':
                self.assertEvidenceDoubt(row)

    def test_group_pass_cannot_hide_unresolved_or_failed_subrule(self):
        definition = {'source_definition': {'sub_rules': [{'seq': 1}, {'seq': 2}]}}
        documents = [{'doc_code': 'DOC-1', 'fields': {}, 'sources': {},
            'machine_fields': {'terms': {'evidence': [{'page': 1, 'text': 'Term confirmed'}]}}}]
        refs = [{'doc_code': 'DOC-1', 'page': 1, 'text': 'Term confirmed'}]
        item = {'status': 'pass', 'subrule_results': [
            {'seq': 1, 'status': 'pass', 'reason': 'Met', 'evidence_refs': refs},
            {'seq': 2, 'status': 'needs_review', 'reason': 'Missing condition', 'evidence_refs': []}]}
        self.assertFalse(_consistent_group_result(item, definition, documents))
        item['subrule_results'][1] = {
            'seq': 2, 'status': 'fail', 'reason': 'Contradiction', 'evidence_refs': refs}
        self.assertFalse(_consistent_group_result(item, definition, documents))
        item['subrule_results'][1] = {
            'seq': 2, 'status': 'pass', 'reason': 'Met', 'evidence_refs': refs}
        self.assertTrue(_consistent_group_result(item, definition, documents))

    def test_sdk_unavailable_records_gap_instead_of_http_model_fallback(self):
        client=self.client(lambda request:httpx.Response(400))
        with patch('app.business_review.c1.run_business_analysis',side_effect=ImportError('not delivered')):
            row=decide('{}',[Question('r','condition')],client)['items']['r']
        self.assertEqual(row['status'],'needs_review')
        self.assertIn('sdk_ImportError',row['reason'])
        self.assertEqual(len(client.calls),2)


class WorkingValuesAndReviewTests(unittest.TestCase):
    def test_conflict_low_confidence_no_bbox_and_page_errors_do_not_erase_sdk_value(self):
        documents=[doc('DRAWDOWN_INSTRUCTION','100.00'),doc('PAYMENT_INSTRUCTION','40.00')]
        original=copy.deepcopy([d.fields for d in documents])
        decision=field_decisions(documents[0])['amount']
        self.assertEqual(decision['working_value'],'100.00')
        self.assertEqual(decision['verification_status'],'conflict')
        result=next(r for r in run_all(documents) if r.rule_id=='DRAWDOWN_VS_PAYMENT__AMOUNT')
        self.assertEqual(result.status.value,'fail')
        self.assertIn('60.00',result.why)
        self.assertEqual([d.fields for d in documents],original)

    def test_all_ids_including_pass_fail_na_batch_and_partial_failure(self):
        findings=[dict(finding_id=str(i),rule_id=str(i),rule_name='rule',raw_status=['pass','fail','skip','warn'][i%4],
            status=['pass','fail','not_applicable','needs_review'][i%4],why='original computation',
            requires_resolution=True,automation_blocked=True) for i in range(14)]
        findings.append(dict(rule_id='OCR_PARSE_QUALITY_REVIEW',tier='parse_quality',status='needs_review'))
        payloads=[]
        def sdk(operation,payload):
            payloads.append(payload)
            if len(payloads)==2: raise RuntimeError('one batch failed')
            return {'items':[dict(id=item['id'],status='pass',confidence=.2,reason='source and unit corrected',
                reminder=['check source later'],evidence_refs=[]) for item in payload['items']], 'model_trace':[],'error':None}
        client=C1Client('https://jev.test/v1','synthetic','','',transport=httpx.MockTransport(lambda request:httpx.Response(400)))
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED',True), \
             patch('app.business_review.c1_workflow.C1Client',return_value=client), \
             patch('app.business_review.c1.run_business_analysis',side_effect=sdk):
            out=run_c1(task([doc('COMMERCIAL_CONTRACT','1.00')]), findings, _has_complete_source_location)
        ids=[item['id'] for payload in payloads for item in payload['items']]
        self.assertEqual(len(ids),14)
        self.assertEqual(set(ids),{str(i) for i in range(14)})
        self.assertEqual([len(p['items']) for p in payloads],[3,3,3,3,2])
        self.assertEqual(out['executed_nodes'],14)
        self.assertEqual(out['decided_nodes'],0)
        self.assertEqual(out['unknown_nodes'],14)
        self.assertEqual(findings[1]['status'],'needs_review')
        self.assertTrue(findings[1]['hard_rule_difference'])
        self.assertIn('原确定性失败',blocking_reason(findings[1]))
        self.assertIn('check source later', findings[0]['reminder'])
        self.assertTrue(findings[0]['requires_resolution'])
        self.assertEqual(findings[3]['status'],'needs_review')
        self.assertEqual(findings[0]['rule_result_before_c1']['why'],'original computation')

    def test_source_groups_previously_missing_now_have_explicit_results(self):
        findings={r.rule_id:r for r in run_all([])}
        self.assertIn('DRAWDOWN_VS_PAYMENT__CURRENCY',findings)
        self.assertIn('DRAWDOWN__COMMITMENT_TEXT',findings)
        self.assertEqual(findings['DRAWDOWN_VS_PAYMENT__CURRENCY'].status.value,'skip')
        self.assertIn('不设币种相等约束',findings['DRAWDOWN_VS_PAYMENT__CURRENCY'].why)
        self.assertIn('未提供标准全文',findings['DRAWDOWN__COMMITMENT_TEXT'].why)

    def test_commitment_uses_canonical_field_without_inventing_standard(self):
        document=doc('DRAWDOWN_INSTRUCTION','100.00')
        document.fields['commitment']='Actual commitment from source'
        document.fields['commitment_text']='Obsolete alias must not win'
        finding=next(r for r in run_all([document]) if r.rule_id=='DRAWDOWN__COMMITMENT_TEXT')
        self.assertEqual(finding.status.value,'warn')
        self.assertEqual(finding.detail[0][1],'Actual commitment from source')
        self.assertIn('未提供标准全文',finding.why)

    def test_stale_task_version_cannot_apply_sdk_pass(self):
        from app.business_review.c1_rule_review import review_rules
        case=task([doc('COMMERCIAL_CONTRACT','1.00')])
        findings=[dict(rule_id='A',raw_status='warn',status='needs_review',why='original')]
        def response(state, questions, client, *, jev_state=None, sdk_state=None):
            self.assertIsNotNone(jev_state)
            self.assertIsNotNone(sdk_state)
            self.assertLess(len(jev_state), len(state))
            self.assertIn('task_version', jev_state)
            case.documents[0].fields['amount']='2.00'
            return {'items':{'A':{'status':'pass','reason':'old input','trace':[]}}}
        with patch('app.business_review.c1_rule_review.decide',side_effect=response):
            review_rules(case,findings,None)
        self.assertEqual(findings[0]['status'],'needs_review')
        self.assertEqual(findings[0]['route'],'stale_input')

    def test_real_task_route_saves_working_values_before_deterministic_results(self):
        from app.business_review.orchestration import run_and_persist
        engine=create_engine('sqlite://');self.addCleanup(engine.dispose);Base.metadata.create_all(engine)
        with Session(engine) as db:
            case=models.ReviewTask(task_code='SDK-ROUTE',borrower='synthetic',drawdown_currency='CNY',drawdown_amount=100)
            for kind,value in [('DRAWDOWN_INSTRUCTION','100.00'),('PAYMENT_INSTRUCTION','40.00')]:
                d=doc(kind,value)
                case.documents.append(models.Document(doc_code=kind,type_code=models.DocumentType(kind),fields=d.fields,field_sources={}))
            db.add(case);db.flush()
            run_and_persist(db,case,actor_id=9,run_models=False)
            db.flush()
            actual=db.query(models.CheckResult).filter_by(task_id=case.id,rule_id='DRAWDOWN_VS_PAYMENT__AMOUNT').one()
            self.assertEqual(actual.status.value,'fail')
            self.assertIn('60.00',actual.why)
            self.assertEqual(case.documents[0].fields['amount'],'100.00')
            before=input_fingerprint(case)
            from app.business_review.service import persist_working_values
            persist_working_values(case,actor_id=9)
            self.assertEqual(input_fingerprint(case),before)

    def test_working_value_persists_and_report_preserves_version_and_reminder(self):
        engine=create_engine('sqlite://');self.addCleanup(engine.dispose);Base.metadata.create_all(engine)
        with Session(engine) as db:
            case=models.ReviewTask(task_code='SDK-PERSIST',borrower='synthetic',drawdown_currency='CNY',drawdown_amount=100)
            originals=[]
            for kind,value in [('DRAWDOWN_INSTRUCTION','100.00'),('PAYMENT_INSTRUCTION','40.00')]:
                d=doc(kind,value);originals.append(copy.deepcopy(d.fields['_parsing']))
                case.documents.append(models.Document(doc_code=kind,type_code=models.DocumentType(kind),fields=d.fields,field_sources={}))
            db.add(case);db.flush()
            with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED',False):
                review=create_review_run(db,case,actor_id=7)
            self.assertEqual(case.documents[0].fields['amount'],'100.00')
            self.assertEqual(case.documents[0].fields['_parsing'],originals[0])
            self.assertEqual(case.documents[0].fields['_auto_adoptions']['amount']['actor_id'],7)
            self.assertEqual(review.input_hash,input_fingerprint(case))
            review.findings=[dict(rule_id='synthetic',rule_name='rule',status='pass',why='AI independent',
                reminder=['manual check'],requires_resolution=False, c1_review={'status':'pass','stage':'sdk','reason':'AI independent'},
                rule_result_before_c1={'status':'fail'})]
            report=render_business_review_report(case,review,process_report=True)
            self.assertIn('manual check',report)
            self.assertIn('原结论',report)
            self.assertEqual(review.findings[0]['status'],'pass')
