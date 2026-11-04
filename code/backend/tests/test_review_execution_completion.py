"""Isolated synthetic receipts and transport fixtures, never live business tests."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.business_review.c1 import C1Client, ReviewInputMismatch
from app.business_review.c1_rule_review import review_rules
from app.business_review.c1_workflow import run_c1
from app.business_review.service import run_response, input_fingerprint
from app.parsing.borrower import borrower_suggestion
from tests.test_business_review_subtraction import finding
from tests import test_c1_all_rules as c1_fixtures


class BorrowerPrefillTests(unittest.TestCase):
    def setUp(self):
        self.names = '(1) Synthetic A; (2) Synthetic B; ' * 30
        self.documents = [
            {'type_code': 'FACILITY_LETTER', 'fields': [{'key': 'borrower', 'value': self.names}]},
            {'type_code': 'PAYMENT_INSTRUCTION',
             'fields': [{'key': 'remitter_name', 'value': 'Synthetic remitter'}]}]
        self.context = {'borrowers': [
            {'id': 'a', 'value': {'name': 'Synthetic A'}},
            {'id': 'b', 'value': {'name': 'Synthetic B'}}], 'selected_borrower_id': None}

    def test_group_register_keeps_all_names_and_uses_labelled_remitter_assumption(self):
        before = copy.deepcopy(self.documents)
        self.assertEqual(borrower_suggestion(self.documents, self.context),
                         ('Synthetic remitter', 'payment_remitter_assumption'))
        self.assertEqual(self.documents, before)

    def test_missing_transaction_party_stays_empty_without_blocking_analysis(self):
        self.assertEqual(borrower_suggestion(self.documents[:1], self.context), ('', 'none'))

    def test_existing_selected_borrower_wins_over_group_list_and_remitter(self):
        self.context['selected_borrower_id'] = 'b'
        self.assertEqual(borrower_suggestion(self.documents, self.context),
                         ('Synthetic B', 'fol_borrower_registry'))

    def test_single_fol_borrower_keeps_its_original_name_without_truncation(self):
        name = 'Synthetic complete legal borrower name'
        self.documents[0]['fields'][0]['value'] = name
        self.assertEqual(borrower_suggestion(self.documents, {'borrowers': []}),
                         (name, 'document_field:FACILITY_LETTER'))


class ReviewExecutionCompletionTests(unittest.TestCase):
    def setUp(self):
        doc = SimpleNamespace(doc_code='DOC', type_code='COMMERCIAL_CONTRACT',
            fields={'seller': 'Synthetic original seller'},
            field_sources={'seller': {'page': 1, 'text': 'Synthetic original seller'}},
            field_verifications=[], pdf_file=None)
        self.task = c1_fixtures.AllRuleReviewTests.make_task([doc])
        from app.models import TaskStatus
        self.task.status = TaskStatus.TO_RECHECK
        self.refs = [{'doc_code': 'DOC', 'page': 1, 'text': 'Synthetic original seller'}]

    def run_review(self, findings, response):
        client = C1Client()
        options = {'side_effect': response} if isinstance(response, Exception) else {'return_value': response}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client', return_value=client), \
             patch('app.business_review.c1.run_business_analysis', **options):
            return run_c1(self.task, findings, lambda source: True)

    def test_evidence_doubt_retains_other_results_and_is_not_technical_retry_or_approval(self):
        answer = {'id': 'DOUBT', 'status': 'pass', 'reason': 'Original AI assessment',
                  'reminder': ['Original reminder'], 'evidence_refs': [
                      {'doc_code': 'DOC', 'page': 1, 'text': 'Not in the original'}]}
        findings = [finding('GOOD'), finding('DOUBT')]
        response = {'items': [
            {'id': 'GOOD', 'status': 'pass', 'reason': 'Matches original', 'evidence_refs': self.refs}, answer]}
        before = copy.deepcopy(response)
        model = self.run_review(findings, response)
        self.assertEqual(response, before)
        self.assertEqual([row['status'] for row in findings], ['pass', 'pass'])
        doubt = findings[1]['c1_review']
        self.assertEqual(doubt['trace'][-1]['original_result'], answer)
        self.assertEqual(doubt['analysis_diagnostics'][0]['code'], 'unsupported_evidence')
        self.assertIn(answer['reason'], findings[1]['reason'])
        self.assertIn('Original reminder', findings[1]['reminder'])
        self.assertEqual(findings[0]['evidence_refs'][0]['verification_status'], 'unverified')
        self.assertNotIn('page', findings[0]['evidence_refs'][0])
        self.assertEqual(findings[1]['evidence_refs'][0]['verification_status'], 'unverified')
        self.assertNotIn('page', findings[1]['evidence_refs'][0])
        self.assertFalse(model['retryable'])
        self.assertEqual(model['status'], 'completed')
        self.assertFalse(doubt['final_approval'])
        run = SimpleNamespace(id=1, input_hash=input_fingerprint(self.task),
            created_at=None, findings=findings, decision_model=model, advisories={})
        shown = run_response(run, self.task)
        self.assertEqual(shown['status'], 'ready_for_approval')
        self.assertFalse(shown['retryable'])
        with patch('app.business_review.c1_rule_review.decide') as sdk:
            reused = review_rules(self.task, [finding('GOOD'), finding('DOUBT')], None,
                                  previous_findings=findings)
        sdk.assert_not_called()
        self.assertEqual(reused['reused_rule_ids'], ['GOOD', 'DOUBT'])

    def test_group_inconsistency_preserves_original_answer_without_claiming_service_failure(self):
        refs = self.refs
        answer = {'id': 'GROUP', 'status': 'pass', 'reason': 'Original group analysis',
            'evidence_refs': refs, 'subrule_results': [
                {'seq': 1, 'status': 'pass', 'reason': 'Met', 'evidence_refs': refs},
                {'seq': 2, 'status': 'needs_review', 'reason': 'Missing condition'}]}
        definition = {'source_definition': {'sub_rules': [{'seq': 1}, {'seq': 2}]}}
        with patch('app.business_review.c1_rule_review._source_rule', return_value=definition):
            findings = [finding('GROUP')]
            model = self.run_review(findings, {'items': [answer]})
        row = findings[0]['c1_review']
        self.assertEqual(row['status'], 'needs_review')
        self.assertFalse(model['retryable'])
        self.assertNotIn('service_error', row)
        self.assertEqual(row['trace'][-1]['analysis_issue'], 'inconsistent_group_result')
        self.assertEqual(row['trace'][-1]['original_result'], answer)
        self.assertEqual(row['evidence_refs'][0]['verification_status'], 'unverified')
        self.assertNotIn('page', row['evidence_refs'][0])

    def test_timeout_and_unreadable_response_remain_real_retryable_failures(self):
        for response in (httpx.ReadTimeout('Synthetic timeout'), 'unreadable',
                         {'items': []}, {'items': [{'id': 'A', 'status': 'pass', 'reason': {}}]}):
            with self.subTest(response=response):
                findings = [finding('A')]
                model = self.run_review(findings, response)
                self.assertTrue(model['retryable'])
                self.assertTrue(findings[0]['c1_review']['service_error'])
                self.assertEqual(findings[0]['status'], 'needs_review')
                self.assertFalse(findings[0]['c1_review']['final_approval'])

    def test_old_sdk_input_version_is_rejected_without_applying_the_returned_analysis(self):
        findings = [finding('A')]
        before = copy.deepcopy(findings)
        with self.assertRaises(ReviewInputMismatch):
            self.run_review(findings, {'task_version': 'obsolete-synthetic-version', 'items': [
                {'id': 'A', 'status': 'pass', 'reason': 'Old result', 'evidence_refs': self.refs}]})
        self.assertEqual(findings, before)
