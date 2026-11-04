"""Old tasks remain editable without claiming uncomputed associations."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import HTTPException

from app import models
from app.business_review.associations import association_out, update_receipt


class LegacyAssociationEditTests(unittest.TestCase):
    def task(self):
        payment = models.Document(id=11, doc_code='PAYMENT-1',
            type_code=models.DocumentType.PAYMENT_INSTRUCTION, fields={}, field_sources={})
        contract = models.Document(id=12, doc_code='CONTRACT-1',
            type_code=models.DocumentType.COMMERCIAL_CONTRACT, fields={}, field_sources={})
        return models.ReviewTask(id=1, task_code='LEGACY', borrower='Borrower',
            drawdown_currency='CNY', drawdown_amount=100, submitted_by=1,
            association_confirmation_required=False, association_data=None,
            documents=[payment, contract])

    def test_legacy_task_can_assign_materials_without_ai_or_read_side_writes(self):
        task = self.task()
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('unexpected AI')):
            projected = association_out(task, SimpleNamespace(decision_model={}))
            self.assertEqual(projected['groups'][0]['payment_doc_id'], 11)
            self.assertEqual(projected['groups'][0]['material_doc_ids'], [])
            self.assertEqual(projected['unassigned_document_ids'], [12])
            self.assertIsNone(task.association_data)
            saved = update_receipt(task, [SimpleNamespace(payment_doc_id=11, material_doc_ids=[12])],
                1, confirm=True, latest_run=SimpleNamespace(decision_model={}))
        task.association_data = saved
        self.assertEqual(association_out(task)['groups'][0]['material_doc_ids'], [12])
        self.assertEqual(saved['events'][0]['actor_id'], 1)
        self.assertEqual(saved['receipt']['groups'][0]['association_source'], 'maker')

    def test_saved_ai_receipt_is_preserved(self):
        task = self.task()
        receipt = {'groups': [{'payment_doc_id': 11, 'relations': [], 'reason': 'Original AI doubt'}],
            'input_basis': 'original', 'unassigned_document_ids': [12]}
        task.association_data = {'receipt': receipt, 'status': 'saved'}
        with patch('app.business_review.transaction_groups.resolve_groups', side_effect=AssertionError('unexpected recompute')):
            result = association_out(task)
        self.assertEqual(result['groups'][0]['reason'], 'Original AI doubt')
        self.assertEqual(task.association_data['receipt'], receipt)

    def test_mode_change_keeps_facts_and_resumes_only_when_waiting(self):
        from app.routers.tasks import update_task_association_mode
        from app.schemas import TaskAssociationModeIn
        task = self.task()
        maker = SimpleNamespace(id=1, role=models.Role.OPERATOR)
        db = SimpleNamespace(commit=lambda: None)
        with patch('app.routers.tasks._get_task', return_value=task), \
             patch('app.routers.tasks.lock_task_inputs', return_value=task), \
             patch('app.routers.tasks.latest_review_run', return_value=None), \
             patch('app.business_review.execution.latest_execution', return_value=None), \
             patch('app.business_review.execution.enqueue_review') as enqueue:
            result = update_task_association_mode('LEGACY', TaskAssociationModeIn(required=True), db, maker)
            self.assertTrue(result['required'])
            self.assertNotIn('receipt', task.association_data)
            enqueue.assert_not_called()
            task.association_data = {**task.association_data, 'status': 'awaiting_confirmation'}
            update_task_association_mode('LEGACY', TaskAssociationModeIn(required=False), db, maker)
            enqueue.assert_called_once_with(db, task, maker.id, advance_stage=True,
                change_scope={'kind': 'associations', 'parse_document_ids': []})
            self.assertEqual(task.association_data['status'], 'reviewing')
            self.assertEqual(len(task.association_data['events']), 2)
            with self.assertRaises(HTTPException) as denied:
                update_task_association_mode('LEGACY', TaskAssociationModeIn(required=True), db,
                    SimpleNamespace(id=2, role=models.Role.REVIEWER))
            self.assertEqual(denied.exception.status_code, 403)

    def test_relation_only_review_reuses_recognition_but_evaluates_all_documents(self):
        from app.business_review.orchestration import evaluate_snapshot
        task = self.task()
        task.documents[0].fields = {'_parsing': {'run_id': 'cached-real-parse'}}
        scope = {'kind': 'associations', 'parse_document_ids': []}
        with patch('app.business_review.parsing_refresh.refresh_task_documents',
                   side_effect=AssertionError('unchanged originals must not be re-recognized')), \
             patch('app.business_review.service.persist_working_values'), \
             patch('app.business_review.orchestration.run_all', return_value=['all-rules']) as rules, \
             patch('app.business_review.orchestration.evaluate_review',
                   return_value=(['findings'], {})) as review:
            results, evaluation, resolution = evaluate_snapshot(
                task, None, 1, change_scope=scope)
        self.assertEqual({doc.id for doc in rules.call_args.args[0]}, {11, 12})
        self.assertEqual(review.call_args.args[1], ['all-rules'])
        self.assertEqual(evaluation[1]['change_scope'], scope)
        self.assertIsNone(resolution)
