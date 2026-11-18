"""Explicit commands must not buy reviews of unselected changed/new instances."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.business_review.scoped_review import evaluate_selected, review_scope, select_findings


class ExplicitScopeIsolationTests(TestCase):
    def setUp(self):
        self.snapshot = {'rules': {key: {'version': 1, 'content_hash': key}
                                  for key in ('ONE', 'TWO', 'THREE')}}
        self.task = SimpleNamespace(documents=[], association_data={'pending_review_changes': {
            'doc_codes': ['PI-NEW'], 'document_types': ['PAYMENT_INSTRUCTION'],
            'association_changed': True}})
        self.old = [self.finding('ONE:A', 'ONE'), self.finding('TWO:A', 'TWO')]
        self.previous = SimpleNamespace(id=9, input_hash='old', findings=self.old,
            decision_model={'rule_settings_snapshot': {'versions': deepcopy(self.snapshot['rules'])}})

    def finding(self, identity, rule):
        return dict(finding_id=identity, rule_id=rule, status='pass', risk_level='low',
            rule_revision=deepcopy(self.snapshot['rules'][rule]),
            reuse_basis={'document_codes': ['PI-OLD'], 'hash': identity},
            transaction_scope={'payment': 'old'}, requires_resolution=False,
            evidence_refs=[{'doc_code': 'PI-OLD', 'page': 1, 'text': identity}],
            c1_review={'stage': 'sdk', 'status': 'pass', 'trace': [{'text': identity}]},
            reason='saved answer', why='saved answer')

    def scope(self, **kwargs):
        with patch('app.business_review.service.input_fingerprint', return_value='new'):
            return review_scope(self.previous, self.task, self.snapshot, **kwargs)

    def test_explicit_rule_does_not_absorb_changed_rule_versions(self):
        self.snapshot['rules']['TWO']['version'] = 2
        scope = self.scope(rule_ids=['ONE'])
        self.assertEqual(scope['rule_ids'], ['ONE'])
        self.assertTrue(scope['explicit_selection'])
        self.assertTrue(scope['input_changed'])

    def test_instance_does_not_absorb_new_changed_or_failed_peers(self):
        current = deepcopy(self.old)
        current[1]['transaction_scope'] = {'payment': 'changed'}
        current[1]['reuse_basis']['hash'] = 'changed'
        self.old[1]['c1_review']['service_error'] = 'invalid_sdk_item'
        current.append(self.finding('THREE:NEW', 'THREE'))
        scope = self.scope(finding_ids=['ONE:A'])
        scope.update(shared_facility_context_changed=True, changed_document_codes=['PI-OLD'])
        selected, retained = select_findings(current, self.previous, scope, self.snapshot, self.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE:A'])
        self.assertEqual([row['finding_id'] for row in retained], ['TWO:A', 'THREE:NEW'])
        self.assertTrue(all(row['pending_review'] for row in retained))

    def test_rule_selects_current_instances_including_new_ones_of_only_that_rule(self):
        self.snapshot['rules']['TWO']['version'] = 2
        current = deepcopy(self.old) + [self.finding('ONE:NEW', 'ONE'), self.finding('THREE:NEW', 'THREE')]
        selected, retained = select_findings(current, self.previous, self.scope(rule_ids=['ONE']),
                                             self.snapshot, self.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE:A', 'ONE:NEW'])
        self.assertEqual([row['finding_id'] for row in retained], ['TWO:A', 'THREE:NEW'])

    def test_instance_ids_take_precedence_over_rule_ids(self):
        selected, _ = select_findings(deepcopy(self.old), self.previous,
            self.scope(finding_ids=['ONE:A'], rule_ids=['TWO']), self.snapshot, self.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE:A'])

    def test_unselected_new_instance_has_no_ai_or_reuse_and_remains_selectable(self):
        current = deepcopy(self.old) + [self.finding('THREE:NEW', 'THREE')]

        def complete_selected(task, selected, *args, **kwargs):
            for finding in selected:
                finding['c1_review'] = {'stage': 'sdk', 'status': 'pass', 'trace': []}
            return {'calls': [{'actual_selected': [f['finding_id'] for f in selected]}]}

        with patch('app.business_review.c1_workflow.run_c1', side_effect=complete_selected) as run:
            receipt = evaluate_selected(self.task, current, self.previous,
                self.scope(finding_ids=['ONE:A']), self.snapshot, lambda _: True)
        self.assertEqual([f['finding_id'] for f in run.call_args.args[1]], ['ONE:A'])
        pending = current[-1]
        self.assertEqual(pending['finding_id'], 'THREE:NEW')
        self.assertTrue(pending['pending_review'])
        self.assertEqual(pending['status'], 'needs_review')
        self.assertIsNone(pending['risk_level'])
        self.assertNotIn('c1_review', pending)
        self.assertNotIn('reused_from_run_id', pending)
        self.assertNotIn('THREE:NEW', receipt['reused_rule_ids'])
        self.assertEqual(receipt['status'], 'partial')
        self.assertGreater(receipt['unknown_nodes'], 0)
        self.assertIn('THREE:NEW', receipt['partial_review']['pending_finding_ids'])
        # It is a real saved instance in the next run, not a fabricated baseline.
        next_run = SimpleNamespace(id=10, findings=current, input_hash='new', decision_model=receipt)
        with patch('app.business_review.service.input_fingerprint', return_value='new'):
            next_scope = review_scope(next_run, self.task, self.snapshot, finding_ids=['THREE:NEW'])
        selected, _ = select_findings(deepcopy(current), next_run, next_scope, self.snapshot, self.task)
        self.assertEqual([f['finding_id'] for f in selected], ['THREE:NEW'])

    def test_unselected_old_answer_revision_and_evidence_are_preserved_as_pending(self):
        original = deepcopy(self.old)
        self.snapshot['rules']['TWO']['version'] = 2
        current = deepcopy(self.old)
        current[1]['reuse_basis']['hash'] = 'new original'
        current[1]['transaction_scope'] = {'payment': 'new'}
        with patch('app.business_review.c1_workflow.run_c1', return_value={'calls': []}):
            receipt = evaluate_selected(self.task, current, self.previous,
                self.scope(finding_ids=['ONE:A']), self.snapshot, lambda _: True)
        retained = current[1]
        for key in ('c1_review', 'rule_revision', 'evidence_refs', 'reuse_basis'):
            self.assertEqual(retained[key], original[1][key])
        self.assertTrue(retained['pending_review'])
        self.assertEqual(retained['status'], 'needs_review')
        self.assertEqual(retained['reused_from_run_id'], 9)
        self.assertEqual(receipt['decided_nodes'], 1)
        self.assertEqual(self.old, original)

    def test_automatic_and_affected_commands_still_include_changed_and_new_findings(self):
        self.snapshot['rules']['TWO']['version'] = 2
        for mode in ('auto', 'affected'):
            with self.subTest(mode=mode):
                current = deepcopy(self.old) + [self.finding('THREE:NEW', 'THREE')]
                scope = self.scope(review_mode=mode)
                self.assertFalse(scope['explicit_selection'])
                selected, retained = select_findings(current, self.previous, scope, self.snapshot, self.task)
                self.assertEqual([f['finding_id'] for f in selected], ['ONE:A', 'TWO:A', 'THREE:NEW'])
                self.assertFalse(retained)

    def test_pending_summary_does_not_repeat_superseded_missing_evidence_cause(self):
        from app.business_review.review_summary import summary_section
        for top_level in (False, True):
            with self.subTest(top_level=top_level):
                prior = self.old[1]
                cause = {'review_issue': 'missing_evidence', 'summary_issue_key': 'old-missing-contract',
                         'summary_issue_reason': '旧材料缺少合同，请补合同。'}
                prior.update(status='needs_review', reminder=['请提供旧缺失合同'])
                prior['c1_review'].update(cause, status='needs_review')
                if top_level:
                    prior.update(cause)
                original_review = deepcopy(prior['c1_review'])
                current = deepcopy(self.old)
                current[1]['reuse_basis']['hash'] = 'new supplied contract'
                _, retained = select_findings(current, self.previous,
                    self.scope(finding_ids=['ONE:A']), self.snapshot, self.task)
                pending = retained[0]
                summary = summary_section(retained)
                self.assertEqual(summary['items'][0]['reason'], pending['reason'])
                self.assertNotIn(cause['summary_issue_reason'], summary['message'])
                self.assertNotIn('请提供旧缺失合同', summary['message'])
                self.assertEqual(pending['c1_review'], original_review)
