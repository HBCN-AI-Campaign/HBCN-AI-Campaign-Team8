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
from app.business_review.c1 import C1Client, Question, decide, review_payload, _consistent_group_result, _evidence_refs_supported
from app.business_review.c1_rule_review import _source_rule, review_rules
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


def request_state(base, rules):
    return json.dumps(review_payload(base, [(Question(rule['rule_id'], 'fixture'), rule)
                                          for rule in rules], 'deepseek'))


class SDKRouteTests(unittest.TestCase):
    def assertEvidenceDoubt(self, row):
        self.assertEqual(row['status'], 'needs_review')
        self.assertNotIn('service_error', row)
        self.assertEqual(row['trace'][-1]['analysis_issue'], 'unsupported_evidence')
        self.assertIn('待核实', row['reason'])



    def test_raw_completion_cause_is_context_and_does_not_gate_ai_initial_results(self):
        for state in ('pass', 'needs_review'):
            with self.subTest(state=state):
                finding = {'finding_id': 'SUPPORTING__AMOUNT', 'rule_id': 'SUPPORTING__AMOUNT', 'raw_status': 'warn',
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
        findings = [{'finding_id': rid, 'rule_id': rid, 'status': 'needs_review', 'raw_status': 'warn',
                     'why': '运单金额未决', 'automation_blocked': False}]
        answer = {'items': [{'id': rid, 'status': 'needs_review', 'reason': '保留缺失分类冲突'}],
                  'model_trace': [], 'error': None}
        client = C1Client()
        with patch('app.business_review.c1.run_business_analysis', return_value=answer) as sdk:
            result = review_rules(task([document]), findings, client)
        sdk.assert_called_once()
        payload = sdk.call_args.args[1]
        received = payload['authorized_evidence']['documents'][0]
        self.assertNotIn('documents', payload)
        self.assertEqual(payload['visible_document_codes'], ['WAYBILL'])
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
        rules = [{'finding_id': 'SUPPORTING__AMOUNT', 'rule_id': 'SUPPORTING__AMOUNT'}]
        projected = json.loads(request_state(base, rules))
        self.assertEqual(projected['documents'][0]['_rule_fields'], metadata)
        self.assertEqual(projected['documents'][0]['fields'], {})







    def test_sdk_unknown_or_transaction_batch_keeps_full_context(self):
        base = {'task_id': 7, 'task_version': 'v1', 'documents': [
            {'doc_code': 'FOL-1', 'type_code': 'FACILITY_LETTER', 'fields': {'facility': 'F', 'rate': '5%'}},
            {'doc_code': 'GOODS-1', 'type_code': 'COMMERCIAL_CONTRACT', 'fields': {'goods': 'steel'}},
            {'doc_code': 'ACCOUNT-1', 'type_code': 'PAYMENT_INSTRUCTION', 'fields': {'account': 'A'}}]}
        rules = [{'finding_id': 'UNKNOWN_CHECK', 'rule_id': 'UNKNOWN_CHECK', 'source_definition': {'text': 'retain'}}]
        context = json.loads(request_state(base, rules))
        self.assertEqual(context['documents'], base['documents'])
        self.assertEqual(context['rules'], rules)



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
        compact = json.loads(request_state(base, [{'finding_id': 'FACILITY_APPLICABILITY', 'rule_id': 'FACILITY_APPLICABILITY', 'source_definition': {'x': 'y'}}]))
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
        rules = [{'finding_id': rid, 'rule_id': rid, 'source_definition': {'original_rule': rid},
                  'source_mapping_rows': [{'source_row': i}]} for i, rid in enumerate(rule_ids)]
        batches = [[rules[(offset + index) % len(rules)] for index in range(size)]
                   for offset, size in enumerate([6, 6, 6, 6, 6, 6, 3])]
        self.assertEqual([len(batch) for batch in batches], [6, 6, 6, 6, 6, 6, 3])
        self.assertEqual({rule['rule_id'] for batch in batches for rule in batch}, set(rule_ids))
        original = copy.deepcopy(base)
        for batch in batches:
            with self.subTest(rules=[rule['rule_id'] for rule in batch]):
                compact = request_state(base, batch)
                context = json.loads(compact)
                self.assertEqual({k: v for k, v in context.items() if k != 'items'}, {**base, 'rules': batch})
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
        mixed = [rules[0], {'finding_id': 'UNKNOWN_CHECK', 'rule_id': 'UNKNOWN_CHECK'}]
        self.assertEqual({k: v for k, v in json.loads(request_state(base, mixed)).items() if k != 'items'}, {**base, 'rules': mixed})

    def test_deepseek_verdict_is_effective_without_a_second_model_vote(self):
        client=C1Client()
        with patch('app.business_review.c1.run_business_analysis',return_value={'items':[
            {'id':'r','status':'fail','reason':'actual mismatch','confidence':.4}], 'model_trace':[], 'error':None}) as sdk:
            row=decide('{}',[Question('r','condition')],client)['items']['r']
        self.assertEqual(row['status'],'needs_review')
        self.assertEvidenceDoubt(row)
        self.assertEqual(row['route'],'deepseek')
        self.assertEqual(len(client.calls),1)
        sdk.assert_called_once()

    def test_bad_or_missing_sdk_item_is_isolated(self):
        client=C1Client()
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
        client = C1Client()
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
        client=C1Client()
        with patch('app.business_review.c1.run_business_analysis',side_effect=ImportError('not delivered')):
            row=decide('{}',[Question('r','condition')],client)['items']['r']
        self.assertEqual(row['status'],'needs_review')
        self.assertIn('sdk_ImportError',row['reason'])
        self.assertEqual(len(client.calls),1)


class WorkingValuesAndReviewTests(unittest.TestCase):
    def test_conflict_low_confidence_no_bbox_and_page_errors_do_not_erase_sdk_value(self):
        documents=[doc('DRAWDOWN_INSTRUCTION','100.00'),doc('PAYMENT_INSTRUCTION','40.00')]
        original=copy.deepcopy([d.fields for d in documents])
        decision=field_decisions(documents[0])['amount']
        self.assertEqual(decision['working_value'],'100.00')
        self.assertEqual(decision['verification_status'],'conflict')
        result=next(r for r in run_all(documents) if r.rule_id=='R17S01')
        self.assertEqual(result.status.value,'fail')
        self.assertIn('40.00 < 提款金额 100.00',result.why)
        self.assertEqual([d.fields for d in documents],original)

    def test_all_ids_including_pass_fail_na_batch_and_partial_failure(self):
        findings=[dict(finding_id=str(i),rule_id=str(i),rule_name='rule',raw_status=['pass','fail','skip','warn'][i%4],
            status=['pass','fail','not_applicable','needs_review'][i%4],why='original computation',
            requires_resolution=True,automation_blocked=True) for i in range(14)]
        findings.append(dict(finding_id='OCR_PARSE_QUALITY_REVIEW', rule_id='OCR_PARSE_QUALITY_REVIEW',tier='parse_quality',status='needs_review'))
        payloads=[]
        def sdk(operation, payload, *, model):
            payloads.append(payload)
            if len(payloads)==2: raise RuntimeError('one batch failed')
            return {'items':[dict(id=item['id'],status='pass',confidence=.2,reason='source and unit corrected',
                reminder=['check source later'],evidence_refs=[]) for item in payload['items']], 'model_trace':[],'error':None}
        client=C1Client()
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED',True), \
             patch('app.business_review.c1_workflow.C1Client',return_value=client), \
             patch('app.business_review.c1.run_business_analysis',side_effect=sdk), \
             patch('app.business_review.c1_rule_review._source_rule', side_effect=lambda rid: {
                 'source_definition': {'docs': ['CONTRACT'] if int(rid) < 7 else ['PAYMENT']}}):
            out=run_c1(task([doc('COMMERCIAL_CONTRACT','1.00')]), findings, _has_complete_source_location)
        ids=[item['id'] for payload in payloads for item in payload['items']]
        self.assertEqual(len(ids),14)
        self.assertEqual(set(ids),{str(i) for i in range(14)})
        self.assertEqual([len(p['items']) for p in payloads],[7,7])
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
        self.assertIn('R16S01',findings)
        self.assertIn('R15S01',findings)
        self.assertEqual(findings['R16S01'].status.value,'skip')
        self.assertIn('缺少提款指令或支付指令',findings['R16S01'].why)
        self.assertIn('缺少提款指令',findings['R15S01'].why)

    def test_commitment_uses_canonical_field_without_inventing_standard(self):
        document=doc('DRAWDOWN_INSTRUCTION','100.00')
        document.fields['commitment']='Actual commitment from source'
        document.fields['commitment_text']='Obsolete alias must not win'
        finding=next(r for r in run_all([document]) if r.rule_id=='R15S01')
        self.assertEqual(finding.status.value,'warn')
        self.assertEqual(finding.detail[0][1],'Actual commitment from source')
        self.assertIn('未提供标准全文',finding.why)

    def test_stale_task_version_cannot_apply_sdk_pass(self):
        from app.business_review.c1_rule_review import review_rules
        case=task([doc('COMMERCIAL_CONTRACT','1.00')])
        findings=[dict(finding_id='A', rule_id='A',raw_status='warn',status='needs_review',why='original')]
        def response(state, questions, client):
            self.assertIn('task_version', json.loads(state))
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
            actual=db.query(models.CheckResult).filter_by(task_id=case.id,rule_id='R17S01').one()
            self.assertEqual(actual.status.value,'fail')
            self.assertIn('40.00 < 提款金额 100.00',actual.why)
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
            review.findings=[dict(finding_id='synthetic', rule_id='synthetic',rule_name='rule',status='pass',why='AI independent',
                reminder=['manual check'],requires_resolution=False, c1_review={'status':'pass','stage':'sdk','reason':'AI independent'},
                rule_result_before_c1={'status':'fail'})]
            report=render_business_review_report(case,review,process_report=True)
            self.assertIn('manual check',report)
            self.assertIn('原结论',report)
            self.assertEqual(review.findings[0]['status'],'pass')
