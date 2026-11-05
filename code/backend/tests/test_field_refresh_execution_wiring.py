"""Synthetic wiring tests: real refresh/application and isolated SQL persistence."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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


if __name__ == '__main__':
    unittest.main()
