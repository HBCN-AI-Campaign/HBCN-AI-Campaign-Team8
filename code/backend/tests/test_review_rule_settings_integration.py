"""Existing review/queue/C1 chain with real rule revisions in isolated SQLite."""
from copy import deepcopy
import json
import socket
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base
from app import workbench_mail_models  # Register the existing mail tables before isolated create_all.
from app.business_review.execution import enqueue_review, _execute
from app.business_review.incremental import _rule_revisions, basis, code_version
from app.business_review.service import evaluate_review, record_resolution, run_response
from app.business_review.report import render_business_review_report
from app.execution.queue import get_queue_app
from app.rule_engine.base import RuleResult, Status
from app.rule_management.migrate import migrate
from app.rule_management.schemas import RuleEdit
from app.rule_management.service import capture_snapshot, get_revision, save_revision


class ReviewRuleSettingsTests(unittest.TestCase):
    def setUp(self):
        original_connect = socket.socket.connect
        def offline_connect(sock, address):
            # Windows asyncio builds its internal socketpair over loopback.
            caller = sys._getframe(1)
            if (caller.f_code.co_name == '_fallback_socketpair'
                    and caller.f_code.co_filename == socket.__file__):
                return original_connect(sock, address)
            raise AssertionError('Offline only')
        self.network = patch.object(socket.socket, 'connect', offline_connect)
        self.network.start()
        self.addCleanup(self.network.stop)
        for target, value in [
            ('app.assistant_review_knowledge.live_shared_catalog', []),
            ('app.assistant_review_knowledge.personal_request',
             httpx.Response(200, json={'documents': []})),
        ]:
            connection = patch(target, return_value=value)
            connection.start()
            self.addCleanup(connection.stop)
        self.engine = create_engine('sqlite:///:memory:')
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        migrate(self.engine, isolated_test=True)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        get_queue_app(self.engine)
        with self.sessions() as db:
            db.add_all([models.User(id=101, username='snapshot-operator', display_name='合成经办',
                role=models.Role.OPERATOR, hashed_password='unused'),
                models.User(id=102, username='snapshot-reviewer', display_name='合成复核',
                role=models.Role.REVIEWER, hashed_password='unused')])
            task = models.ReviewTask(task_code='SNAPSHOT-TEST', borrower='Synthetic',
                drawdown_currency='USD', submitted_by=101, status=models.TaskStatus.PENDING,
                association_confirmation_required=False)
            task.documents = [models.Document(doc_code='PAY-A', type_code=models.DocumentType.PAYMENT_INSTRUCTION,
                fields={'amount': '100.00', 'currency': 'USD', 'payment_account': '000123'},
                field_sources={key: {'page': 1, 'bbox': [.1, .1, .9, .3], 'text': 'Synthetic source'}
                               for key in ('amount', 'currency', 'payment_account')})]
            db.add(task)
            db.commit()
            self.task_id, self.doc_id = task.id, task.documents[0].id
        self.results = [RuleResult('R17S01', 'Synthetic amount', 'Synthetic', Status.FAIL,
                                   why='Synthetic code difference', rule_no=17, sub_no=1)]
        self.sdk_calls = []

    def edit(self, *, rule_id='R17S01', keys=('amount', 'currency', 'payment_account'),
             enabled=True, prompt='CURRENT_PROMPT', data_dependencies=()):
        with self.sessions() as db:
            current = get_revision(db, rule_id)
            value = RuleEdit(expected_version=current['version'], description='CURRENT_DESCRIPTION',
                ai_prompt=prompt, dependencies=[{'document_type': 'PAYMENT_INSTRUCTION', 'field_key': key}
                                              for key in keys], data_dependencies=list(data_dependencies),
                importance='low', enabled=enabled)
            if data_dependencies:
                with patch('app.assistant_rule_data_sources.trusted_shared_document',
                           return_value=SimpleNamespace(content_sha256='d' * 64, title='Synthetic sanctions list')):
                    saved = save_revision(db, rule_id, value, db.get(models.User, 102))
            else:
                saved = save_revision(db, rule_id, value, db.get(models.User, 102))
            db.commit()
            return saved

    def accept(self):
        with self.sessions() as db:
            row = enqueue_review(db, db.get(models.ReviewTask, self.task_id), 101, advance_stage=True)
            db.commit()
            return row.id

    def request(self, request_id):
        with self.sessions() as db:
            row = db.get(models.ExecutionRequest, request_id)
            return {key: deepcopy(getattr(row, key)) for key in
                    ('id', 'task_id', 'stage', 'owner_id', 'input_version', 'payload', 'result')}

    def respond(self, operation, payload, *, model):
        self.sdk_calls.append(deepcopy(payload))
        return {'items': [{'id': item['id'], 'status': 'needs_review', 'review_issue': 'missing_evidence',
            'reason': 'Synthetic independent evidence gap', 'reminder': [], 'evidence_refs': [],
            'related_fields': [{'doc_id': self.doc_id, 'field_key': 'amount'}],
            'subrule_results': [{'seq': sub['seq'], 'status': 'needs_review',
                'reason': 'Synthetic gap', 'evidence_refs': []}
                for sub in item['rule_result']['source_definition'].get('sub_rules', [])]}
            for item in payload['items']]}

    def execute(self, request_id, *, respond=None, results=None):
        with patch('app.business_review.execution.SessionLocal', self.sessions), \
                patch('app.business_review.orchestration.run_all', return_value=results or self.results), \
                patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1.run_business_analysis', side_effect=respond or self.respond), \
                patch('app.workbench_mail_service.plan_mail_update', return_value=None), \
                patch('app.rule_management.service.capture_snapshot', side_effect=AssertionError('Retry must not read head')):
            return _execute(self.request(request_id))

    def latest(self):
        with self.sessions() as db:
            return db.scalars(select(models.BusinessReviewRun).order_by(models.BusinessReviewRun.id.desc())).first()

    def test_supplemental_item_information_survives_queue_into_model_and_result(self):
        self.edit()
        self.execute(self.accept())
        first = self.latest()
        note = 'Synthetic user-provided calendar source, must be verified'
        with self.sessions() as db:
            task = db.get(models.ReviewTask, self.task_id)
            finding = next(f for f in first.findings if f['rule_id'] == 'R17S01')
            request = enqueue_review(db, task, 101, change_scope={
                'kind': 'rules', 'source_run_id': first.id,
                'finding_ids': [finding['finding_id']], 'rule_ids': [],
                'parse_document_ids': [], 'supplemental_info': note})
            db.commit()
            request_id = request.id
        self.sdk_calls.clear()
        self.execute(request_id)
        self.assertTrue(self.sdk_calls)
        self.assertIn(note, self.sdk_calls[0]['items'][0]['definition'])
        saved = next(f for f in self.latest().findings if f['rule_id'] == 'R17S01')
        self.assertEqual(saved['supplemental_info'], note)

    def test_rule_data_dependency_is_injected_with_exact_source_receipt(self):
        dependency = {'document_id': '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc',
            'library': 'shared', 'owner_id': None,
            'content_sha256': 'd' * 64, 'purpose': '核对名单命中', 'applicability': '按审核日期'}
        self.edit(data_dependencies=[dependency])
        request_id = self.accept()
        passage = {'page': 7, 'chunk_id': 'chunk-7', 'text': 'Synthetic listed party',
            'text_sha256': 'e' * 64, 'external_source_ref': 'KB-test',
            'reader_url': '/api/assistant/v1/rag/library/documents/source'}
        source = {'document_id': dependency['document_id'], 'content_sha256': dependency['content_sha256'],
            'title': 'Synthetic sanctions list', 'purpose': dependency['purpose'],
            'applicability': dependency['applicability'], 'status': 'loaded', 'passages': [passage]}
        def respond(operation, payload, *, model):
            response = self.respond(operation, payload, model=model)
            for item in response['items']:
                if item['id'] == 'R17S01':
                    item['evidence_refs'] = [
                        {'external_source_ref': 'KB-test', 'text': passage['text'], 'page': 7},
                    ]
            return response

        with patch('app.business_review.rule_data_dependencies.load_rule_data_dependency', return_value=source):
            self.execute(request_id, respond=respond)
        rule = next(rule for payload in self.sdk_calls for rule in payload['rules']
                    if rule.get('rule_id') == 'R17S01')
        self.assertEqual(rule['rule_settings']['data_dependencies'], [dependency])
        self.assertEqual(rule['data_dependency_sources'][0]['passages'][0]['chunk_id'], 'chunk-7')
        request = next(payload for payload in self.sdk_calls if any(
            item.get('id') == 'R17S01' for item in payload.get('items', [])))
        definition = next(item['definition'] for item in request['items'] if item['id'] == 'R17S01')
        self.assertIn('返回的检索片段不是完整名单', definition)
        self.assertIn('只有完整且可核验的名单范围足以支持时', definition)
        self.assertIn('本次主体以case_customer_identity建单中英文为准', request['case_customer_context'])
        self.assertIn('DRAWDOWN_BORROWER_UNRESOLVED不作为本次补件依据', request['case_customer_context'])
        self.assertIn('汇款人、买方等独立主体检查不变', request['case_customer_context'])
        finding = next(row for row in self.latest().findings if row['rule_id'] == 'R17S01')
        self.assertEqual(finding['data_dependency_receipts'][0]['document_id'], dependency['document_id'])
        self.assertEqual(finding['c1_review']['data_dependency_receipts'][0]['content_sha256'], 'd' * 64)
        self.assertEqual(finding['c1_review']['evidence_refs'][0]['verification_status'], 'verified')

    def test_all_frozen_library_dependencies_reach_sdk_and_receipts(self):
        document_id = '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc'
        dependencies = [dict(document_id=document_id, library=library, owner_id=owner,
            content_sha256=sha * 64, purpose='本项依据', applicability='本次规则')
            for library, owner, sha in [('shared', None, 'd'), ('personal', 102, 'e')]]
        with patch('app.assistant_rule_data_sources.resolve_rule_data_dependency',
                   side_effect=lambda db, dependency, actor_id: dependency):
            self.edit(data_dependencies=dependencies)
        request_id = self.accept()
        sources = [{**dependency, 'title': dependency['library'], 'status': 'loaded',
                    'passages': [{'page': index + 1, 'chunk_id': f'chunk-{index}',
                                  'text': f'Synthetic source {index}'}]}
                   for index, dependency in enumerate(dependencies)]
        with patch('app.business_review.rule_data_dependencies.load_rule_data_dependency',
                   side_effect=sources) as load:
            self.execute(request_id)
        self.assertEqual([call.args[0] for call in load.call_args_list], dependencies)
        rule = next(rule for payload in self.sdk_calls for rule in payload['rules']
                    if rule.get('rule_id') == 'R17S01')
        self.assertEqual(rule['rule_settings']['data_dependencies'], dependencies)
        self.assertEqual(rule['data_dependency_sources'],
                         [{key: value for key, value in source.items() if key != 'status'}
                          for source in sources])
        finding = next(row for row in self.latest().findings if row['rule_id'] == 'R17S01')
        for receipts in (finding['data_dependency_receipts'], finding['c1_review']['data_dependency_receipts']):
            self.assertEqual([(r['library'], r['document_id'], r['content_sha256']) for r in receipts],
                             [(d['library'], d['document_id'], d['content_sha256']) for d in dependencies])

    def test_unavailable_rule_data_dependency_stays_explicit_and_other_rule_runs(self):
        from app.business_review.rule_data_dependencies import DependencyUnavailable
        dependency = {'document_id': '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc',
            'content_sha256': 'd' * 64, 'purpose': '核对名单命中', 'applicability': '按审核日期'}
        self.edit(data_dependencies=[dependency])
        request_id = self.accept()
        other = RuleResult('R18S01', 'Synthetic independent rule', 'Synthetic', Status.WARN,
                           why='Independent source check', rule_no=18, sub_no=1)
        with patch('app.business_review.rule_data_dependencies.load_rule_data_dependency',
                   side_effect=DependencyUnavailable('版本已撤回')):
            self.execute(request_id, results=[*self.results, other])
        called_ids = {item['id'] for payload in self.sdk_calls for item in payload['items']}
        self.assertNotIn('R17S01', called_ids)
        self.assertIn('R18S01', called_ids)
        finding = next(row for row in self.latest().findings if row['rule_id'] == 'R17S01')
        self.assertEqual(finding['c1_review']['route'], 'rule_data_dependency_unavailable')
        self.assertEqual(finding['c1_review']['data_dependency_receipts'][0]['status'], 'unavailable')
        self.assertEqual(finding['data_dependency_receipts'][0]['passages'], [])
        self.assertEqual(finding['data_dependency_receipts'][0]['reason'], '版本已撤回')

    def test_queue_identity_contains_snapshot_and_same_settings_are_idempotent(self):
        self.edit()
        first = self.accept()
        self.assertEqual(first, self.accept())
        old = self.request(first)
        self.edit(keys=('amount', 'currency'))
        fresh = self.accept()
        self.assertNotEqual(first, fresh)
        new = self.request(fresh)
        self.assertEqual(old['input_version'], new['input_version'])
        self.assertNotEqual(old['payload']['rule_settings_snapshot']['snapshot_hash'],
                            new['payload']['rule_settings_snapshot']['snapshot_hash'])
        self.assertEqual(len(old['payload']['rule_settings_snapshot']['rules']['R17S01']['dependencies']), 3)
        self.assertEqual(self.request(first)['payload'], old['payload'])

    def test_worker_uses_frozen_snapshot_and_history_does_not_join_current_heads(self):
        old_revision = self.edit()
        first = self.accept()
        self.edit(keys=('amount', 'currency'), prompt='NEWER_PROMPT')
        self.execute(first)
        old = self.latest()
        row = next(f for f in old.findings if f['rule_id'] == 'R17S01')
        self.assertEqual(row['rule_revision']['version'], old_revision['version'])
        self.assertEqual(len(row['related_fields']), 3)
        self.assertEqual(row['rule_result_before_c1']['raw_status'], 'fail')
        serialized = json.dumps(old.findings, sort_keys=True)
        current_item = self.sdk_calls[0]['items'][0]
        self.assertIn('CURRENT_PROMPT', current_item['definition'])
        self.assertNotIn('NEWER_PROMPT', current_item['definition'])
        self.assertNotIn('implementation', current_item['rule_result']['rule_settings'])
        self.assertNotIn('snapshot_hash', current_item['rule_result']['rule_settings'])
        self.assertEqual(current_item['rule_result']['source_definition']['sub_rules'][0]['logic'], 'CURRENT_PROMPT')
        self.assertIn('source_definition_original', current_item['rule_result'])
        second = self.accept()
        self.execute(second)
        fresh = self.latest()
        newer = next(f for f in fresh.findings if f['rule_id'] == 'R17S01')
        self.assertEqual(len(newer['related_fields']), 2)
        self.assertNotEqual(row['reuse_basis'], newer['reuse_basis'])
        with self.sessions() as db:
            historic = db.get(models.BusinessReviewRun, old.id)
            task = db.get(models.ReviewTask, self.task_id)
            self.assertEqual(json.dumps(historic.findings, sort_keys=True), serialized)
            self.assertEqual(len(next(f for f in run_response(historic, task)['findings']
                                     if f['rule_id'] == 'R17S01')['related_fields']), 3)
            html = render_business_review_report(task, historic, process_report=True)
            self.assertIn('v' + str(old_revision['version']), html)
            self.assertIn('payment_account', html)

    def test_disabled_rule_never_calls_ai_or_fabricates_pass(self):
        self.edit(enabled=False)
        request_id = self.accept()
        self.execute(request_id, respond=lambda *a, **k: self.fail('Disabled must not call SDK'))
        run = self.latest()
        row = next(f for f in run.findings if f['rule_id'] == 'R17S01')
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['raw_status'], 'skip')
        self.assertEqual(row['rule_result_before_c1']['status'], 'fail')
        self.assertEqual(row['c1_review']['execution_status'], 'not_run')
        self.assertFalse(row['rule_settings_enabled'])
        self.assertEqual(run.decision_model['executed_nodes'], 0)
        self.assertFalse(run.decision_model['retryable'])
        self.assertEqual(run.decision_model['skipped'][0]['code'], 'rule_settings_disabled')
        with self.sessions() as db:
            html = render_business_review_report(db.get(models.ReviewTask, self.task_id), run,
                                                 process_report=True)
            self.assertIn('C1未执行（规则设置已停用）', html)
            self.assertNotIn('C1规则复核 1 项', html)

    def test_editing_a_rechecks_same_batch_b_and_archives_its_disposition(self):
        self.edit()
        other = RuleResult('R18S01', 'Synthetic B', 'Synthetic', Status.WARN,
                           why='Synthetic B raw', rule_no=18, sub_no=1)
        first_request = self.accept()
        self.execute(first_request, results=[*self.results, other])
        first = self.latest()
        self.assertTrue(any({item['id'] for item in payload['items']} == {'R17S01', 'R18S01'}
                            for payload in self.sdk_calls))
        with self.sessions() as db:
            record_resolution(db, db.get(models.ReviewTask, self.task_id),
                db.get(models.BusinessReviewRun, first.id), finding_id='R18S01',
                action='acknowledge', reason='Synthetic reviewer disposition',
                actor=db.get(models.User, 102))
            db.commit()
        first_b = next(f for f in self.latest().findings if f['finding_id'] == 'R18S01')
        self.edit(keys=('amount', 'currency'), prompt='A_EDITED')
        self.sdk_calls.clear()
        second_request = self.accept()
        self.assertNotEqual(first_request, second_request)
        self.execute(second_request, results=[*self.results, other])
        second = self.latest()
        rows = {f['finding_id']: f for f in second.findings}
        self.assertEqual({i['id'] for p in self.sdk_calls for i in p['items']},
                         {'R17S01', 'R18S01'})
        self.assertNotEqual(rows['R18S01']['reuse_basis'], first_b['reuse_basis'])
        self.assertIsNone(rows['R18S01']['resolution'])
        self.assertEqual(rows['R18S01']['previous_resolution'], first_b['resolution'])
        self.assertTrue(rows['R18S01']['resolution_review_required'])
        self.assertIsNone(rows['R17S01'].get('reused_from_run_id'))
        self.assertNotEqual(rows['R17S01']['reuse_basis'],
                            next(f['reuse_basis'] for f in first.findings if f['finding_id'] == 'R17S01'))

    def test_editing_a_reuses_different_batch_b_and_its_disposition(self):
        self.edit()
        other = RuleResult('R07S01', 'Synthetic other batch', 'Synthetic', Status.WARN,
                           why='Synthetic other raw', rule_no=7, sub_no=1)
        self.execute(self.accept(), results=[*self.results, other])
        first = self.latest()
        self.assertEqual({tuple(item['id'] for item in payload['items']) for payload in self.sdk_calls},
                         {('R17S01',), ('R07S01',)})
        with self.sessions() as db:
            record_resolution(db, db.get(models.ReviewTask, self.task_id),
                db.get(models.BusinessReviewRun, first.id), finding_id='R07S01',
                action='acknowledge', reason='Synthetic separate batch disposition',
                actor=db.get(models.User, 102))
            db.commit()
        first_b = next(f for f in self.latest().findings if f['finding_id'] == 'R07S01')
        self.edit(keys=('amount', 'currency'), prompt='A_EDITED')
        self.sdk_calls.clear()
        self.execute(self.accept(), results=[*self.results, other])
        second = self.latest()
        rows = {f['finding_id']: f for f in second.findings}
        self.assertEqual([i['id'] for p in self.sdk_calls for i in p['items']], ['R17S01'])
        self.assertEqual(rows['R07S01']['reuse_basis'], first_b['reuse_basis'])
        self.assertEqual(rows['R07S01']['reused_from_run_id'], first.id)
        self.assertEqual(rows['R07S01']['resolution'], first_b['resolution'])

    def test_unchanged_disabled_b_keeps_legacy_disposition_but_revision_change_reopens_it(self):
        self.edit()
        self.edit(rule_id='R18S01', enabled=False)
        other = RuleResult('R18S01', 'Synthetic disabled B', 'Synthetic', Status.WARN,
                           why='Synthetic B raw', rule_no=18, sub_no=1)
        self.execute(self.accept(), results=[*self.results, other])
        first = self.latest()
        with self.sessions() as db:
            # New disabled checks require no acknowledgement. Seed only a
            # historical disposition to verify that existing audits survive.
            saved = db.get(models.BusinessReviewRun, first.id)
            findings = deepcopy(saved.findings)
            disabled = next(f for f in findings if f['finding_id'] == 'R18S01')
            self.assertFalse(disabled['requires_resolution'])
            disabled['resolution'] = {'action': 'acknowledge', 'reason': 'Legacy disabled acknowledgement',
                                      'actor_id': 102, 'run_id': first.id}
            saved.findings = findings
            db.commit()
        first_b = next(f for f in self.latest().findings if f['finding_id'] == 'R18S01')
        self.edit(keys=('amount', 'currency'), prompt='A_EDITED')
        self.sdk_calls.clear()
        self.execute(self.accept(), results=[*self.results, other])
        second = self.latest()
        second_b = next(f for f in second.findings if f['finding_id'] == 'R18S01')
        self.assertEqual([i['id'] for p in self.sdk_calls for i in p['items']], ['R17S01'])
        self.assertEqual(second_b['reuse_basis'], first_b['reuse_basis'])
        self.assertEqual(second_b['reused_from_run_id'], first.id)
        self.assertEqual(second_b['resolution'], first_b['resolution'])
        self.assertEqual(second_b['status'], 'needs_review')
        self.assertEqual(second_b['c1_review']['execution_status'], 'not_run')
        self.assertIn('R18S01', second.decision_model['reused_rule_ids'])
        self.edit(rule_id='R18S01', enabled=False, prompt='B_NEW_DISABLED_REVISION')
        self.sdk_calls.clear()
        self.execute(self.accept(), results=[*self.results, other])
        third = self.latest()
        third_b = next(f for f in third.findings if f['finding_id'] == 'R18S01')
        self.assertEqual(self.sdk_calls, [])
        self.assertNotEqual(third_b['reuse_basis'], second_b['reuse_basis'])
        self.assertIsNone(third_b['resolution'])
        self.assertEqual(third_b['previous_resolution'], first_b['resolution'])
        self.assertTrue(third_b['resolution_review_required'])
        self.assertEqual(third_b['c1_review']['execution_status'], 'not_run')
        self.assertNotIn('R18S01', third.decision_model['reused_rule_ids'])

    def test_disabling_previously_executed_rule_does_not_reuse_old_ai_pass(self):
        self.edit()
        self.execute(self.accept())
        first = self.latest()
        with self.sessions() as db:
            saved = db.get(models.BusinessReviewRun, first.id)
            findings = deepcopy(saved.findings)
            row = next(f for f in findings if f['finding_id'] == 'R17S01')
            row['status'] = 'pass'
            row['c1_review']['status'] = 'pass'
            row['c1']['items']['R17S01']['status'] = 'pass'
            saved.findings = findings
            db.commit()
        self.edit(enabled=False)
        self.execute(self.accept(), respond=lambda *a, **k: self.fail('Disabled must not call SDK'))
        current = self.latest()
        row = next(f for f in current.findings if f['finding_id'] == 'R17S01')
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['c1_review']['execution_status'], 'not_run')
        self.assertNotIn('R17S01', current.decision_model['reused_rule_ids'])

    def test_unrelated_rule_edit_does_not_invalidate_diagnostics_or_facility_gate(self):
        diagnostics = [
            dict(finding_id='PARSE:PAY-A', rule_id='PARSING_READY', tier='parse_quality',
                 node_type='parse_quality', status='needs_review', raw_status='warn',
                 why='Synthetic parsing gap', suggestion='Inspect source',
                 evidence=[[None, 'PAY-A']], automation_blocked=False, completion_cause=None),
            dict(finding_id='FACILITY_APPLICABILITY', rule_id='FACILITY_APPLICABILITY',
                 tier='strong_rule', node_type='business_c1', status='needs_review',
                 raw_status='warn', why='Synthetic facility gap', suggestion='Inspect source',
                 evidence=[], automation_blocked=False, completion_cause=None),
        ]
        version = code_version()
        with self.sessions() as db:
            old = capture_snapshot(db)
            task = db.get(models.ReviewTask, self.task_id)
            before = [basis(task, finding, version, {}, rule_snapshot=old)
                      for finding in diagnostics]
        self.edit(prompt='UNRELATED_A_EDIT')
        with self.sessions() as db:
            current = capture_snapshot(db)
            task = db.get(models.ReviewTask, self.task_id)
            after = [basis(task, finding, version, {}, rule_snapshot=current)
                     for finding in diagnostics]
        self.assertNotEqual(old['snapshot_hash'], current['snapshot_hash'])
        self.assertEqual(before, after)
        self.assertTrue(all(item['rule_settings'] is None for item in after))

    def test_aggregate_reuse_uses_explicit_subrules_and_unknown_mapping_is_conservative(self):
        finding = {'rule_id': 'GROUP', 'tier': 'strong_rule', 'node_type': 'business_c1'}
        mapped = {'status': 'mapped', 'source_definition': {
            'id': 'GROUP', 'sub_rules': [{'seq': 1}, {'seq': 2}]}}
        def row(rule_id, seq):
            return {'version': 1, 'content_hash': rule_id,
                    'source_mapping': {'source_definition': {
                        'id': 'GROUP', 'sub_rules': [{'seq': seq}]}}}
        old = {'snapshot_hash': 'whole-old', 'rules': {
            'R01S01': row('R01S01', 1), 'R01S02': row('R01S02', 2),
            'R99S01': {'version': 1, 'content_hash': 'other', 'source_mapping': {}}}}
        unrelated = deepcopy(old)
        unrelated['snapshot_hash'] = 'whole-new'
        unrelated['rules']['R99S01']['version'] = 2
        self.assertEqual(_rule_revisions(finding, old, mapped),
                         _rule_revisions(finding, unrelated, mapped))
        related = deepcopy(unrelated)
        related['rules']['R01S02']['version'] = 2
        self.assertNotEqual(_rule_revisions(finding, old, mapped),
                            _rule_revisions(finding, related, mapped))
        missing = deepcopy(unrelated)
        del missing['rules']['R01S02']
        self.assertEqual(_rule_revisions(finding, missing, mapped),
                         {'snapshot_hash': 'whole-new'})
        self.assertEqual(_rule_revisions(finding, unrelated, {'status': 'unmapped'}),
                         {'snapshot_hash': 'whole-new'})

    def test_committed_request_cannot_resubmit_failed_items_without_live_lease(self):
        self.edit()
        request_id = self.accept()
        other = RuleResult('R18S01', 'Synthetic second rule', 'Synthetic', Status.WARN,
                           why='Synthetic raw', rule_no=18, sub_no=1)
        def first_response(operation, payload, *, model):
            result = self.respond(operation, payload, model=model)
            result['items'] = [i for i in result['items'] if i['id'] != 'R18S01']
            return result
        self.execute(request_id, respond=first_response, results=[*self.results, other])
        first = self.latest()
        self.assertTrue(first.decision_model['retryable'])
        self.edit(keys=('amount', 'currency'), prompt='NOT_FOR_THIS_RETRY')
        self.sdk_calls.clear()
        # The original worker already committed a review receipt. A direct
        # re-entry without a live queue lease must not pay for another review.
        # Failed-subset evaluation is covered by test_resume_failed_review;
        # committed receipt recovery has its own live-lease integration tests.
        with self.assertRaisesRegex(RuntimeError, 'EXECUTION_LEASE_EXPIRED'):
            self.execute(request_id, results=[*self.results, other])
        self.assertEqual(self.sdk_calls, [])
        saved = self.latest()
        self.assertEqual(saved.id, first.id)
        self.assertEqual(saved.decision_model, first.decision_model)
        self.assertEqual(saved.findings, first.findings)

    def test_same_rule_material_instances_keep_distinct_ids_and_field_links(self):
        self.edit(keys=('amount', 'currency'))
        with self.sessions() as db:
            task = db.get(models.ReviewTask, self.task_id)
            task.documents.append(models.Document(doc_code='PAY-B',
                type_code=models.DocumentType.PAYMENT_INSTRUCTION,
                fields={'amount': '200.00', 'currency': 'USD'}, field_sources={}))
            db.commit()
            second_id = task.documents[-1].id
        instances = []
        for doc_id, code in ((self.doc_id, 'PAY-A'), (second_id, 'PAY-B')):
            result = deepcopy(self.results[0])
            result.finding_id, result.document_ids = code + ':R17S01', [doc_id]
            instances.append(result)
        self.execute(self.accept(), results=instances)
        rows = [f for f in self.latest().findings if f['rule_id'] == 'R17S01']
        self.assertEqual({r['finding_id'] for r in rows}, {'PAY-A:R17S01', 'PAY-B:R17S01'})
        self.assertEqual({i['id'] for p in self.sdk_calls for i in p['items']}, {r['finding_id'] for r in rows})
        for row, expected in zip(rows, (self.doc_id, second_id)):
            self.assertEqual({f['doc_id'] for f in row['related_fields']}, {expected})
            self.assertEqual(len(row['related_fields']), 2)
            self.assertEqual({f['doc_id'] for f in row['ai_related_fields']},
                             {self.doc_id} if expected == self.doc_id else set())
        first = self.latest()
        self.edit(keys=('amount',), prompt='A_MULTI_MATERIAL_EDIT')
        self.sdk_calls.clear()
        self.execute(self.accept(), results=instances)
        second = self.latest()
        self.assertEqual({i['id'] for p in self.sdk_calls for i in p['items']},
                         {'PAY-A:R17S01', 'PAY-B:R17S01'})
        self.assertNotEqual({f['finding_id']: f['reuse_basis'] for f in first.findings},
                            {f['finding_id']: f['reuse_basis'] for f in second.findings})
        self.assertFalse(any(f.get('reused_from_run_id') == first.id
                             for f in second.findings if f['rule_id'] == 'R17S01'))

    def test_ai_discovered_field_is_not_limited_to_configured_dependencies(self):
        self.edit(keys=('amount',))
        def respond_extra(operation, payload, *, model):
            response = self.respond(operation, payload, model=model)
            for item in response['items']:
                item['related_fields'] = [{'doc_id': self.doc_id, 'field_key': 'payment_account'}]
            return response
        self.execute(self.accept(), respond=respond_extra)
        row = next(f for f in self.latest().findings if f['rule_id'] == 'R17S01')
        configured = {'doc_id': self.doc_id, 'field_key': 'amount'}
        discovered = {'doc_id': self.doc_id, 'field_key': 'payment_account'}
        self.assertEqual(row['configured_related_fields'], [configured])
        self.assertEqual(row['ai_related_fields'], [discovered])
        self.assertEqual(row['related_fields'], [configured, discovered])

    def test_old_execution_without_snapshot_keeps_history_explicitly_unrecorded(self):
        request_id = self.accept()
        with self.sessions() as db:
            row = db.get(models.ExecutionRequest, request_id)
            row.payload = {k: v for k, v in row.payload.items() if k != 'rule_settings_snapshot'}
            db.commit()
        self.execute(request_id)
        run = self.latest()
        self.assertEqual(run.decision_model['rule_settings_snapshot']['status'], 'not_recorded')
        with self.sessions() as db:
            shown = run_response(run, db.get(models.ReviewTask, self.task_id))
            row = next(f for f in shown['findings'] if f['rule_id'] == 'R17S01')
            self.assertEqual(row['rule_version_status'], 'not_recorded')
            self.assertNotIn('rule_revision', row)
            self.assertIn('历史未记录规则版本', render_business_review_report(
                db.get(models.ReviewTask, self.task_id), run, process_report=True))

    def test_missing_provisioning_is_clear_and_does_not_create_a_queue_request(self):
        from app.rule_management.models import TABLES
        with self.engine.begin() as connection:
            for table in reversed(TABLES):
                table.drop(connection)
        with self.sessions() as db:
            with self.assertRaises(HTTPException) as caught:
                enqueue_review(db, db.get(models.ReviewTask, self.task_id), 101)
            self.assertEqual(caught.exception.status_code, 503)
            self.assertEqual(caught.exception.detail['code'], 'RULE_SETTINGS_UNAVAILABLE')
            self.assertEqual(db.query(models.ExecutionRequest).count(), 0)

    def test_actual_registered_rules_reach_existing_c1_with_frozen_revisions(self):
        request_id = self.accept()
        from app.rule_engine import run_all
        with self.sessions() as db:
            task = db.get(models.ReviewTask, self.task_id)
            results = run_all(task.documents)
        self.execute(request_id, results=results)
        rows = [f for f in self.latest().findings if f['rule_id'].startswith('R') and f.get('rule_no')]
        self.assertEqual(len(rows), 86)
        self.assertTrue(all(f['rule_revision']['version'] == 1 for f in rows))
        self.assertTrue(all(f['rule_settings_snapshot_hash'] for f in rows))
        self.assertLess(len(self.sdk_calls), 86)


if __name__ == '__main__':
    unittest.main()
