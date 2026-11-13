from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from tests.test_scoped_rule_review import ScopedRuleReviewTests
from app.business_review.pending_changes import record_input_change
from app.business_review.scoped_review import review_scope, select_findings, evaluate_selected
from app.business_review.completion_gate import blocking_reason


class ExplicitReviewCommands(TestCase):
    def setUp(self):
        self.f = ScopedRuleReviewTests()
        self.f.setUp()

    def test_saved_changes_accumulate_without_running_models(self):
        task = self.f.task
        task.association_data = {'receipt': {'groups': ['unchanged']}}
        record_input_change(None, task, 1, {'doc_codes': ['A'], 'field_keys': ['amount']})
        record_input_change(None, task, 1, {'doc_codes': ['B'], 'kind': 'associations'})
        self.assertEqual(task.association_data['receipt']['groups'], ['unchanged'])
        self.assertEqual(task.association_data['pending_review_changes']['doc_codes'], ['A', 'B'])
        self.assertTrue(task.needs_recheck)

    def test_single_rerun_receives_note_but_other_changed_results_remain_pending(self):
        current = deepcopy(self.f.old)
        current[1]['reuse_basis']['hash'] = 'changed'
        scope = {'source_run_id': 9, 'finding_ids': ['ONE'], 'input_changed': True,
                 'supplemental_info': '用户提供补充待核实信息'}
        with patch('app.business_review.c1_workflow.run_c1', return_value={'calls': []}) as call:
            evaluate_selected(self.f.task, current, self.f.previous, scope, self.f.snapshot, lambda _: True)
        self.assertEqual(call.call_args.args[1][0]['supplemental_info'], scope['supplemental_info'])
        self.assertNotIn('supplemental_info', current[1])
        self.assertTrue(current[1]['pending_review'])
        self.assertTrue(blocking_reason(current[1]))
        selected, _ = select_findings(current, SimpleNamespace(findings=current), {}, self.f.snapshot, self.f.task)
        self.assertIn('TWO', [f['finding_id'] for f in selected])

    def test_deleted_last_type_still_selects_dependent_rule(self):
        self.f.snapshot['rules']['ONE']['dependencies'] = [{'document_type': 'CONTRACT', 'field_key': 'amount'}]
        self.f.task.documents = self.f.task.documents[1:]
        selected, _ = select_findings(deepcopy(self.f.old), self.f.previous,
            {'changed_document_types': ['CONTRACT']}, self.f.snapshot, self.f.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE'])

    def test_full_review_is_explicit_and_does_not_refresh_manual_fields(self):
        scope = review_scope(self.f.previous, self.f.task, self.f.snapshot, review_mode='all')
        self.assertTrue(scope['force_review'])
        self.assertEqual(scope['parse_document_ids'], [])

    def test_model_change_affected_reviews_all(self):
        self.f.snapshot['review_model'] = 'glm-5.3'
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            scope = review_scope(self.f.previous, self.f.task, self.f.snapshot, review_mode='affected')
        self.assertTrue(scope['shared_facility_context_changed'])

    def test_all_review_stays_full_after_outdated_field_definition_refresh(self):
        from app.business_review.orchestration import evaluate_snapshot
        task = SimpleNamespace(documents=[SimpleNamespace(id=1, doc_code='A', type_code='CONTRACT',
            fields={'_parsing': {'run_id': 'old'}})], task_code='SYNTHETIC')
        scope = {'kind': 'full', 'parse_document_ids': [], 'force_review': True, 'source_run_id': 9}
        with patch('app.business_review.parsing_refresh.outdated_definition_document_ids', return_value=[1]), \
             patch('app.business_review.parsing_refresh.refresh_task_documents', return_value={
                 'field_resolution': {}, 'changed_documents': ['A']}), \
             patch('app.parsing.current.current_parsing', return_value={'facility_context': None}), \
             patch('app.business_review.service.persist_working_values'), \
             patch('app.business_review.orchestration.run_all', return_value=[]), \
             patch('app.business_review.orchestration.evaluate_review', return_value=([], {})) as evaluate:
            evaluate_snapshot(task, self.f.previous, 1, change_scope=scope, rule_snapshot=self.f.snapshot)
        actual = evaluate.call_args.kwargs['change_scope']
        self.assertEqual(actual['kind'], 'full')
        self.assertTrue(actual['force_review'])
        self.assertEqual(actual['changed_document_codes'], ['A'])

    def test_pending_old_ai_pass_is_not_counted_as_current_decision_and_model_receipt_is_current(self):
        current = deepcopy(self.f.old)
        self.f.old[1]['c1_review']['status'] = 'pass'
        current[1]['reuse_basis']['hash'] = 'changed'
        scope = {'source_run_id': 9, 'finding_ids': ['ONE'], 'input_changed': True}
        self.f.snapshot['review_model'] = 'glm-5.3'
        self.f.previous.decision_model['review_model'] = 'deepseek-v4.1-flash'
        with patch('app.business_review.c1_workflow.run_c1', return_value={'calls': []}):
            receipt = evaluate_selected(self.f.task, current, self.f.previous, scope, self.f.snapshot, lambda _: True)
        self.assertTrue(current[1]['pending_review'])
        self.assertEqual(current[1]['c1_review']['status'], 'pass')  # historical evidence remains intact
        self.assertEqual(receipt['decided_nodes'], 0)
        self.assertEqual(receipt['status'], 'partial')
        self.assertEqual(receipt['review_model'], 'glm-5.3')
