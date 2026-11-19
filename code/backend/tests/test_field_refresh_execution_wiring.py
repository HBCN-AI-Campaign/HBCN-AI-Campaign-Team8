"""Synthetic wiring tests: real refresh/application and isolated SQL persistence."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base
from app.business_review import orchestration, parsing_refresh
from app.parsing.pipeline import field_resolution_definitions, _field_resolution_basis
from tests.test_parsing_definition_reuse import fixture, answer


class FieldRefreshExecutionWiringTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.create_connection', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start()
            self.addCleanup(guard.stop)

    def saved_task(self, stale=('commitment', 'interest_period')):
        task, receipt = fixture()
        task.task_code = 'SYNTHETIC-REFRESH'
        task.borrower = 'Synthetic borrower'
        task.drawdown_currency = 'CNY'
        task.drawdown_amount = 100
        task.submitted_by = 1
        bound = task.documents[0]
        definitions = field_resolution_definitions('FACILITY_LETTER')
        for key, audit in bound.fields['_parsing_current']['fields'].items():
            if key in stale:
                audit['machine'].pop('ai_resolution_basis', None)
            else:
                audit['machine']['ai_resolution_basis'] = _field_resolution_basis(
                    receipt['documents'][0], audit['machine'], definitions[key])
        return task, receipt

    def test_definition_scan_skips_current_fields_and_human_changes(self):
        task, _ = self.saved_task()
        self.assertEqual(parsing_refresh.outdated_definition_document_ids(task), [1])
        task.documents[0].fields['_field_edits'] = [
            {'field_key': 'commitment'}, {'field_key': 'interest_period'}]
        self.assertEqual(parsing_refresh.outdated_definition_document_ids(task), [])

    def test_changed_definition_hash_without_revision_also_refreshes(self):
        task, _ = self.saved_task(stale=())
        machine = task.documents[0].fields['_parsing_current']['fields']['facility_amount']['machine']
        machine['ai_resolution_basis']['definition_sha256'] = 'old-definition'
        self.assertEqual(parsing_refresh.outdated_definition_document_ids(task), [1])

    def test_first_association_review_refreshes_stale_definitions_before_review(self):
        task, _ = self.saved_task()
        scope = {'kind': 'associations', 'parse_document_ids': []}
        refresh_result = {'changed_documents': ['FOL'], 'field_resolution': {'attempted_ids': ['FOL:commitment']}}
        with patch.object(parsing_refresh, 'refresh_task_documents', return_value=refresh_result) as refresh, \
             patch('app.business_review.service.persist_working_values'), \
             patch.object(orchestration, 'run_all', return_value=[]) as rules, \
             patch.object(orchestration, 'evaluate_review', return_value=([], {})) as review:
            _, _, result = orchestration.evaluate_snapshot(task, None, 1, change_scope=scope)
        refresh.assert_called_once_with(task, actor_id=1, resolve_with_ai=True, document_ids=[1])
        self.assertEqual(review.call_args.kwargs['change_scope'], scope)
        self.assertEqual(rules.call_count, 1)
        self.assertEqual(result, refresh_result['field_resolution'])

    def test_failed_resume_with_stale_fields_runs_changed_field_dependencies(self):
        task, _ = self.saved_task()
        previous = SimpleNamespace(id=8)
        scope = {'kind': 'resume_failed', 'parse_document_ids': []}
        with patch.object(parsing_refresh, 'refresh_task_documents', return_value={
                'changed_documents': ['FOL'], 'field_resolution': {}}), \
             patch('app.business_review.service.persist_working_values'), \
             patch('app.business_review.resume_failed.evaluate_failed') as resume, \
             patch.object(orchestration, 'run_all', return_value=[]), \
             patch.object(orchestration, 'evaluate_review', return_value=([], {})) as review:
            orchestration.evaluate_snapshot(task, previous, 1, change_scope=scope)
        resume.assert_not_called()
        self.assertEqual(review.call_args.kwargs['change_scope'], {
            'kind': 'rules', 'rule_ids': [], 'parse_document_ids': [1], 'changed_document_codes': ['FOL']})

    def test_explicit_rule_scope_keeps_requested_rules_and_adds_changed_documents(self):
        task, _ = self.saved_task()
        scope = {'kind': 'rules', 'rule_ids': ['R01S01'], 'parse_document_ids': []}
        with patch.object(parsing_refresh, 'refresh_task_documents', return_value={
                'changed_documents': ['FOL'], 'field_resolution': {}}), \
             patch('app.business_review.service.persist_working_values'), \
             patch.object(orchestration, 'run_all', return_value=[]), \
             patch.object(orchestration, 'evaluate_review', return_value=([], {})) as review:
            orchestration.evaluate_snapshot(task, SimpleNamespace(id=8), 1, change_scope=scope)
        self.assertEqual(review.call_args.kwargs['change_scope']['rule_ids'], ['R01S01'])
        self.assertEqual(review.call_args.kwargs['change_scope']['changed_document_codes'], ['FOL'])
        self.assertNotIn('changed_document_codes', scope)

    def test_refreshed_values_use_real_snapshot_persistence_and_then_reuse(self):
        task, receipt = self.saved_task()
        original = deepcopy(task.documents[0].fields['_parsing'])
        calls = []
        def runner(operation, payload):
            calls.extend(item['id'] for item in payload['items'])
            return {'items': [answer(item['id'], 'Synthetic source-based ' + item['definition']['key'])
                              for item in payload['items']], 'model_trace': []}
        with patch.object(parsing_refresh, 'recover_run', return_value=receipt), \
             patch.object(parsing_refresh, '_native_source_pages', return_value=([], [])), \
             patch('app.parsing.selective_visual.refresh_visual_sources', return_value={}):
            refreshed = parsing_refresh.refresh_task_documents(task, actor_id=1, resolve_with_ai=True,
                runner=runner, document_ids=parsing_refresh.outdated_definition_document_ids(task))
            again = parsing_refresh.refresh_task_documents(task, actor_id=1, resolve_with_ai=True, runner=runner)
        self.assertEqual(set(calls), {'FOL:commitment', 'FOL:interest_period'})
        self.assertEqual(again['field_resolution']['attempted_ids'], [])
        self.assertEqual(task.documents[0].fields['_parsing'], original)
        self.assertEqual(parsing_refresh.outdated_definition_document_ids(task), [])
        self.assertEqual(refreshed['changed_documents'], ['FOL'])

        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with sessionmaker(bind=engine, expire_on_commit=False)() as db:
            saved_task = models.ReviewTask(id=7, task_code=task.task_code, borrower=task.borrower,
                drawdown_currency='CNY', drawdown_amount=100, status=models.TaskStatus.TO_RECHECK)
            saved_task.documents.append(models.Document(id=1, doc_code='FOL',
                type_code=models.DocumentType.FACILITY_LETTER, pdf_file='uploads/original.pdf',
                fields={'original': 'old'}, field_sources={}))
            db.add(saved_task)
            db.commit()
            with patch.object(orchestration, 'lock_task_inputs', return_value=saved_task), \
                 patch.object(orchestration, 'latest_review_run', return_value=None), \
                 patch.object(orchestration, 'input_fingerprint', return_value='unchanged-saved-input'):
                orchestration.lock_review_snapshot(db, task, 'unchanged-saved-input', None)
            db.commit()
            db.expire_all()
            persisted = db.get(models.Document, 1)
            self.assertEqual(persisted.fields['commitment'], 'Synthetic source-based commitment')
            self.assertEqual(persisted.fields['interest_period'], 'Synthetic source-based interest_period')
            self.assertEqual(persisted.fields['_parsing'], original)

    def test_explicit_field_refresh_forces_only_selected_key_without_visual_or_ocr(self):
        task, receipt = self.saved_task(stale=())
        before = deepcopy(task.documents[0].fields)
        requested = []
        def runner(operation, payload):
            requested.extend(item['id'] for item in payload['items'])
            return {'items': [answer(item['id'], 'Selected source-based commitment')
                              for item in payload['items']], 'model_trace': []}
        with patch.object(parsing_refresh, 'recover_run', return_value=receipt), \
             patch.object(parsing_refresh, '_native_source_pages', return_value=([], [])), \
             patch('app.parsing.selective_visual.refresh_visual_sources') as visual:
            refreshed = parsing_refresh.refresh_task_documents(task, actor_id=1, resolve_with_ai=True,
                runner=runner, document_id=1, field_keys=['commitment'])
        self.assertEqual(requested, ['FOL:commitment'])
        self.assertEqual(refreshed['field_resolution']['scope']['field_keys'], ['commitment'])
        self.assertEqual(refreshed['field_resolution']['attempted_ids'], ['FOL:commitment'])
        visual.assert_not_called()
        for key in before:
            if key not in {'commitment', '_parsing_current', '_rule_fields'}:
                self.assertEqual(task.documents[0].fields[key], before[key])

    def test_field_only_persistence_keeps_manual_audits_and_marks_existing_review_stale(self):
        saved = SimpleNamespace(id=1, fields={'amount': '10', '_field_edits': [{'field_key': 'amount', 'value': '10'}],
            '_field_verification_bindings': [{'field_key': 'amount', 'id': 'saved'}]}, field_sources={})
        task = SimpleNamespace(id=7, task_code='SYNTHETIC', status=models.TaskStatus.TO_RECHECK,
            documents=[saved], association_data={})
        snapshot_doc = SimpleNamespace(id=1, fields={'amount': '20', '_field_edits': [{'field_key': 'amount', 'value': 'old'}],
            '_field_verification_bindings': []}, field_sources={'amount': {'page': 1}})
        snapshot = SimpleNamespace(id=7, documents=[snapshot_doc])
        previous = SimpleNamespace(id=42)
        refreshed = {'scope': {'document_ids': [1], 'doc_codes': ['PI'], 'field_keys': ['amount']},
            'changed_documents': ['PI'], 'field_resolution': {'attempted_ids': ['PI:amount'], 'errors': []}}
        db = MagicMock()
        db.get.return_value = task
        with patch('app.business_review.service.lock_task_inputs', return_value=task), \
             patch('app.business_review.service.input_fingerprint', return_value='same-version'), \
             patch('app.business_review.service.latest_review_run', return_value=previous), \
             patch('app.business_review.pending_changes.record_input_change') as record:
            current_task, current_run = parsing_refresh.persist_field_refresh(db, snapshot, 'same-version',
                previous, 1, refreshed)
        self.assertIs(current_task, task)
        self.assertIs(current_run, previous)
        self.assertEqual(saved.fields['amount'], '20')
        self.assertEqual(saved.fields['_field_edits'], [{ 'field_key': 'amount', 'value': '10' }])
        self.assertEqual(saved.fields['_field_verification_bindings'], [{'field_key': 'amount', 'id': 'saved'}])
        self.assertEqual(saved.field_sources, {'amount': {'page': 1}})
        record.assert_called_once()
        event = db.add.call_args.args[0]
        self.assertEqual((event.run_id, event.action), (42, 'resolve_fields_ai'))

    def test_fields_only_worker_dispatches_around_business_review(self):
        from app.business_review import execution
        request = {'payload': {'fields_only': True}}
        with patch.object(execution, '_execute_field_refresh', return_value={'fields_only': True}) as refresh:
            result = execution._execute(request)
        self.assertEqual(result, {'fields_only': True})
        refresh.assert_called_once_with(request)


class PaymentRefreshRouteScopeTests(unittest.TestCase):
    """The existing website command queues only its real material dependencies."""
    def queue(self, *, kind='PAYMENT_INSTRUCTION', document_id=43, previous=True,
              pending=None, input_changed=False, model_changed=False):
        from contextlib import ExitStack
        from app.routers import tasks
        from tests.test_scoped_rule_review import ScopedRuleReviewTests
        fixture=ScopedRuleReviewTests();fixture.setUp()
        prior=fixture.previous if previous else None
        snapshot=deepcopy(fixture.snapshot)
        snapshot['review_model']='glm-5.3' if model_changed else 'deepseek-v4.1-flash'
        fixture.previous.decision_model['rule_settings_snapshot']['review_model']='deepseek-v4.1-flash'
        doc=SimpleNamespace(id=43,doc_code='PI',type_code=kind)
        task=SimpleNamespace(id=7,task_code='SYNTHETIC',documents=[doc],submitted_by=1,
            status=models.TaskStatus.AI_REVIEWING,association_data={
                'pending_review_changes':pending or {}})
        user=SimpleNamespace(id=1,role=models.Role.OPERATOR)
        db=MagicMock()
        with ExitStack() as stack:
            stack.enter_context(patch.object(tasks,'_get_task',return_value=task))
            stack.enter_context(patch.object(tasks,'_require_maker_owner'))
            stack.enter_context(patch.object(tasks,'latest_review_run',return_value=prior))
            stack.enter_context(patch.object(tasks,'get_task_detail',return_value={}))
            stack.enter_context(patch.object(tasks.settings,'BUSINESS_EXECUTION_MODE','postgres'))
            stack.enter_context(patch('app.rule_management.service.capture_snapshot',return_value=snapshot))
            stack.enter_context(patch('app.business_review.service.input_fingerprint',
                return_value='changed' if input_changed else 'same'))
            enqueue=stack.enter_context(patch('app.business_review.execution.enqueue_review',
                return_value=SimpleNamespace(id='execution',owner_id=1)))
            stack.enter_context(patch('app.execution.service.get_execution',return_value={'execution':{}}))
            response=tasks.refresh_task_parsing('SYNTHETIC',db=db,document_id=document_id,user=user)
        self.assertEqual(response['status'],'queued')
        return enqueue.call_args.kwargs,fixture,snapshot

    def test_single_payment_refresh_uses_existing_scope_and_retains_unrelated_code_basis(self):
        kwargs,fixture,snapshot=self.queue()
        scope=kwargs['change_scope']
        self.assertEqual(kwargs['stage'],'refresh');self.assertEqual(kwargs['document_id'],43)
        self.assertEqual(scope['kind'],'rules');self.assertEqual(scope['parse_document_ids'],[])
        self.assertEqual(scope['changed_document_codes'],['PI'])
        self.assertFalse(scope['input_changed'])
        fixture.task.documents[0].doc_code='PI'
        fixture.old[0]['reuse_basis']['document_codes']=['PI']
        current=deepcopy(fixture.old)
        for finding in current:finding['reuse_basis']['hash']='new code'
        from app.business_review.scoped_review import select_findings
        selected,retained=select_findings(current,fixture.previous,scope,snapshot,fixture.task)
        self.assertEqual([f['rule_id'] for f in selected],['ONE'])
        self.assertEqual([f['rule_id'] for f in retained],['TWO','THREE'])
        self.assertTrue(all(not f.get('pending_review') for f in retained))

    def test_other_saved_changes_and_association_changes_are_not_lost(self):
        kwargs,_,_=self.queue(input_changed=True,pending={
            'doc_codes':['OTHER'],'document_types':['COMMERCIAL_CONTRACT'],'association_changed':True})
        scope=kwargs['change_scope']
        self.assertEqual(scope['changed_document_codes'],['OTHER','PI'])
        self.assertEqual(scope['changed_document_types'],['COMMERCIAL_CONTRACT'])
        self.assertTrue(scope['input_changed']);self.assertTrue(scope['shared_facility_context_changed'])

    def test_model_change_preserves_the_existing_all_affected_behavior(self):
        kwargs,_,_=self.queue(model_changed=True)
        self.assertTrue(kwargs['change_scope']['shared_facility_context_changed'])

    def test_facility_full_refresh_and_first_review_keep_original_path(self):
        for options in ({'kind':'FACILITY_LETTER'},{'document_id':None},{'previous':False}):
            with self.subTest(options=options):
                kwargs,_,_=self.queue(**options)
                self.assertIsNone(kwargs['change_scope'])

    def test_fields_only_route_queues_selected_keys_without_review_scope(self):
        from contextlib import ExitStack
        from app.routers import tasks
        document = SimpleNamespace(id=43, doc_code='PI', type_code='PAYMENT_INSTRUCTION')
        task = SimpleNamespace(id=7, task_code='SYNTHETIC', documents=[document], submitted_by=1,
            status=models.TaskStatus.AI_REVIEWING, association_data={}, needs_recheck=False)
        user = SimpleNamespace(id=1, role=models.Role.OPERATOR)
        db = MagicMock()
        with ExitStack() as stack:
            stack.enter_context(patch.object(tasks, '_get_task', return_value=task))
            stack.enter_context(patch.object(tasks, '_require_maker_owner'))
            stack.enter_context(patch.object(tasks.settings, 'BUSINESS_EXECUTION_MODE', 'postgres'))
            enqueue = stack.enter_context(patch('app.business_review.execution.enqueue_review',
                return_value=SimpleNamespace(id='execution', owner_id=1)))
            stack.enter_context(patch('app.execution.service.get_execution', return_value={'execution': {}}))
            stack.enter_context(patch.object(tasks, 'get_task_detail', return_value={}))
            with patch('app.rule_management.service.capture_snapshot', side_effect=AssertionError('NO_REVIEW_SETUP')):
                response = tasks.refresh_task_parsing('SYNTHETIC', db=db, document_id=43,
                    field_keys=['payee_bank_code', 'amount'], fields_only=True, user=user)
        self.assertEqual(response['status'], 'queued')
        self.assertTrue(response['fields_only'])
        self.assertEqual(response['field_keys'], ['amount', 'payee_bank_code'])
        self.assertEqual(enqueue.call_args.kwargs, {'stage': 'refresh', 'document_id': 43,
            'fields_only': True, 'field_keys': ['amount', 'payee_bank_code']})
        self.assertEqual(task.status, models.TaskStatus.AI_REVIEWING)
        self.assertFalse(task.needs_recheck)


if __name__ == '__main__':
    unittest.main()
