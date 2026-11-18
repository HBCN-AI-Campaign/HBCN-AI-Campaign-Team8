"""Offline configuration overlays and explicit two-payment application scopes."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.rule_settings import annotate_current_rule_configuration
from app.business_review.scoped_review import evaluate_selected, changed_rule_ids, select_findings


class DisabledRuleApplicationTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {'rules': {'ONE': {'version': 2, 'content_hash': 'off', 'enabled': False},
                                   'OTHER': {'version': 1, 'content_hash': 'other', 'enabled': True}}}
        self.old = [dict(rule_id='ONE', finding_id='ONE:' + pay, status='fail', risk_level='high',
                         rule_revision={'version': 1, 'content_hash': 'on', 'enabled': True},
                         evidence_refs=[{'quote': pay}], c1_review={'status': 'fail'},
                         transaction_scope={'payment_id': pay}) for pay in ('A', 'B')]
        self.old.append(dict(rule_id='OTHER', finding_id='OTHER', status='pass',
                             rule_revision=deepcopy(self.snapshot['rules']['OTHER']),
                             c1_review={'status': 'pass'}))
        self.previous = SimpleNamespace(id=25, input_hash='input', findings=self.old,
            decision_model={'rule_settings_snapshot': {'versions': {
                'ONE': {'version': 1, 'content_hash': 'on'},
                'OTHER': {'version': 1, 'content_hash': 'other'}}}})
        self.task = SimpleNamespace(documents=[])

    def test_save_overlay_preserves_original_risk_revision_and_evidence(self):
        original = deepcopy(self.old)
        rows = annotate_current_rule_configuration(self.old, self.snapshot)
        self.assertEqual(self.old, original)
        for row, saved in zip(rows[:2], original):
            self.assertFalse(row['current_rule_configuration']['enabled'])
            self.assertTrue(row['current_rule_configuration']['pending_review'])
            self.assertEqual({k: v for k, v in row.items() if k != 'current_rule_configuration'}, saved)
        self.assertTrue(rows[2]['current_rule_configuration']['applied'])

    def test_single_item_keeps_peer_history_pending_then_affected_applies_both(self):
        original = deepcopy(self.old)
        current = deepcopy(self.old)
        for row in current[:2]:
            row.update(rule_revision=deepcopy(self.snapshot['rules']['ONE']),
                       raw_status='skip', status='needs_review', risk_level=None)
        seen = []
        def apply(_task, rows, *args, **kwargs):
            seen.extend(row['finding_id'] for row in rows)
            for row in rows:
                row['c1_review'] = {'status': 'needs_review', 'stage': 'skipped',
                                    'execution_status': 'not_run', 'model': None}
            return {'calls': []}
        with patch('app.business_review.c1_workflow.run_c1', side_effect=apply):
            decision = evaluate_selected(self.task, current, self.previous,
                {'source_run_id': 25, 'finding_ids': ['ONE:A']}, self.snapshot, lambda _: True)
        self.assertEqual(seen, ['ONE:A'])
        self.assertEqual(current[1]['risk_level'], 'high')
        self.assertTrue(current[1]['current_rule_configuration']['pending_review'])
        self.assertEqual(decision['partial_review']['pending_rule_ids'], ['ONE'])
        self.assertEqual(self.old, original)
        # A subsequent affected command still detects the retained old peer,
        # even though the run-level receipt has advanced to the current head.
        self.previous.findings = current
        self.previous.decision_model['rule_settings_snapshot']['versions']['ONE'] = {
            'version': 2, 'content_hash': 'off'}
        self.assertEqual(changed_rule_ids(self.previous, self.snapshot), {'ONE'})
        selected, retained = select_findings(deepcopy(current), self.previous,
            {'rule_ids': ['ONE']}, self.snapshot, self.task)
        self.assertEqual([r['finding_id'] for r in selected], ['ONE:A', 'ONE:B'])
        self.assertEqual([r['finding_id'] for r in retained], ['OTHER'])
        with patch('app.business_review.c1_workflow.run_c1', side_effect=apply):
            evaluate_selected(self.task, current, self.previous,
                {'rule_ids': ['ONE']}, self.snapshot, lambda _: True)
        self.assertEqual(seen, ['ONE:A', 'ONE:A', 'ONE:B'])

    def test_reenabled_configuration_does_not_mislabel_skipped_history_as_executed(self):
        history = deepcopy(self.old[:1])
        history[0].update(rule_revision=deepcopy(self.snapshot['rules']['ONE']),
                          risk_level=None, status='needs_review',
                          c1_review={'stage': 'skipped', 'execution_status': 'not_run'})
        self.snapshot['rules']['ONE'].update(version=3, content_hash='on-again', enabled=True)
        row = annotate_current_rule_configuration(history, self.snapshot)[0]
        self.assertTrue(row['current_rule_configuration']['enabled'])
        self.assertTrue(row['current_rule_configuration']['pending_review'])
        self.assertEqual(row['c1_review']['execution_status'], 'not_run')


if __name__ == '__main__':
    unittest.main()
