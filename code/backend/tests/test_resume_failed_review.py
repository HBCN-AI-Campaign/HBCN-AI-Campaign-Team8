import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.resume_failed import evaluate_failed


class ResumeFailedReviewTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {'snapshot_hash': 'rules'}
        self.scope = {'source_run_id': 8, 'rule_snapshot_hash': 'rules'}
        self.task = SimpleNamespace(documents=[object()])
        self.findings = [dict(finding_id=f'ok{i}', rule_id=f'OK{i}',
            status='needs_review', evidence_refs=[{'text': 'original'}],
            c1_review={'status': 'needs_review', 'trace': [{'runtime_event': 'external_source_receipts'}]})
            for i in range(61)]
        self.findings += [dict(finding_id=f'bad{i}', rule_id=f'BAD{i}', status='needs_review',
            c1_review={'status': 'needs_review', 'service_error': 'invalid_sdk_item'},
            transaction_scope={'scope_id': 'payment:one', 'document_ids': [1, 2]},
            rule_result_before_c1={'status': 'needs_review', 'why': 'original condition'})
            for i in range(26)]
        self.previous = SimpleNamespace(id=8, input_hash='same', findings=self.findings,
            decision_model={'rule_settings_snapshot': self.snapshot})

    @patch('app.business_review.service.input_fingerprint', return_value='same')
    @patch('app.business_review.c1_rule_review._source_rule', return_value={
        'source_definition': {'docs': ['DRAWDOWN_INSTRUCTION', 'FACILITY_LETTER']}})
    def test_keeps_successful_results_and_passes_failed_subset_once_to_shared_planner(self, *_):
        original = deepcopy(self.findings)
        seen = []
        def run(task, findings, *args, **kwargs):
            self.assertIs(task, self.task)
            self.assertTrue(all(f['transaction_scope']['document_ids'] == [1, 2] for f in findings))
            seen.append([f['finding_id'] for f in findings])
            for finding in findings:
                finding['c1_review'] = {'status': 'pass', 'stage': 'sdk'}
                finding['status'] = 'pass'
            return {'calls': [{'operation': 'rule_review'}], 'runs': []}
        with patch('app.business_review.c1_workflow.run_c1', side_effect=run):
            findings, decision = evaluate_failed(self.task, self.previous, self.scope, self.snapshot)
        self.assertEqual([len(ids) for ids in seen], [26])
        self.assertEqual(sum(seen, []), [f'bad{i}' for i in range(26)])
        self.assertEqual(len(decision['reused_rule_ids']), 61)
        self.assertFalse(decision['retryable'])
        self.assertEqual(self.previous.findings, original)
        for actual, before in zip(findings[:61], original[:61]):
            actual = {k: v for k, v in actual.items() if k not in {'reused_from_run_id', 'reused_from_input_hash'}}
            self.assertEqual(actual, before)

    @patch('app.business_review.c1_workflow.run_c1')
    def test_changed_material_or_rule_snapshot_cannot_resume(self, run):
        for digest, snapshot in [('changed', self.snapshot), ('same', {'snapshot_hash': 'changed'})]:
            with self.subTest(digest=digest, snapshot=snapshot):
                with patch('app.business_review.service.input_fingerprint', return_value=digest):
                    with self.assertRaises(ValueError):
                        evaluate_failed(self.task, self.previous, self.scope, snapshot)
        run.assert_not_called()
