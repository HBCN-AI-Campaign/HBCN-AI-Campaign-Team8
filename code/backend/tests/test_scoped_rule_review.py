import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.business_review.scoped_review import changed_rule_ids, evaluate_selected, review_scope, select_findings


class ScopedRuleReviewTests(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(documents=[SimpleNamespace(id=index, doc_code=code, type_code=kind)
            for index, code, kind in [(1, 'A', 'CONTRACT'), (2, 'B', 'PAYMENT'), (3, 'C', 'FACILITY')]])
        self.snapshot = {'rules': {key: {'version': 1, 'content_hash': key}
                                  for key in ('ONE', 'TWO', 'THREE')}, 'snapshot_hash': 'old'}
        self.old = [dict(finding_id=key, rule_id=key, status='needs_review',
                         reuse_basis={'document_codes': [doc], 'hash': key},
                         c1_review={'status': 'needs_review', 'trace': [{'evidence': key}]},
                         reason='saved original', evidence_refs=[{'quote': key}])
                    for key, doc in [('ONE', 'A'), ('TWO', 'B'), ('THREE', 'C')]]
        self.previous = SimpleNamespace(id=9, input_hash='same', findings=self.old,
            decision_model={'rule_settings_snapshot': {'versions': {
                key: {'version': 1, 'content_hash': key} for key in self.snapshot['rules']}}})

    def test_rule_edit_and_changed_field_dependency_run_without_touching_other_answers(self):
        self.snapshot['rules']['TWO']['version'] = 2
        current = deepcopy(self.old)
        for row in current:
            row.update(status='pass', reason='new deterministic input')
            row['reuse_basis']['hash'] = 'new code'
        seen = []
        def run(task, findings, *args, **kwargs):
            self.assertIs(task, self.task)
            self.assertNotIn('previous_findings', kwargs)
            seen.extend(row['finding_id'] for row in findings)
            for row in findings:
                row['c1_review'] = {'status': 'pass'}
            return {'calls': [{'operation': 'actual selected questions'}]}
        original = deepcopy(self.old)
        with patch('app.business_review.c1_workflow.run_c1', side_effect=run):
            decision = evaluate_selected(self.task, current, self.previous,
                {'rule_ids': [], 'changed_document_codes': ['A']}, self.snapshot, lambda _: True)
        self.assertEqual(seen, ['ONE', 'TWO'])
        retained = {k: v for k, v in current[2].items()
                    if k not in {'reused_from_run_id', 'reused_from_input_hash'}}
        self.assertEqual(retained, original[2])
        self.assertEqual(self.old, original)
        self.assertEqual(decision['partial_review']['retained_finding_ids'], ['THREE'])

    def test_explicit_rule_stays_selected_and_automatic_update_finds_edited_rules(self):
        self.snapshot['rules']['TWO']['version'] = 2
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            scope = review_scope(self.previous, self.task, self.snapshot, ['ONE'])
        self.assertEqual(scope['rule_ids'], ['ONE'])
        self.assertTrue(scope['explicit_selection'])
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            self.assertEqual(review_scope(self.previous, self.task, self.snapshot)['rule_ids'], ['TWO'])
        with patch('app.business_review.service.input_fingerprint', return_value='different'):
            scope = review_scope(self.previous, self.task, self.snapshot, ['ONE'])
            self.assertTrue(scope['input_changed'])
            self.assertTrue(review_scope(self.previous, self.task, self.snapshot)['shared_facility_context_changed'])

    def test_user_added_dependencies_and_actual_evidence_reads_are_included(self):
        from app.business_review.scoped_review import select_findings
        self.snapshot['rules']['ONE']['dependencies'] = [{'document_type': 'FACILITY', 'field_key': 'terms'}]
        self.old[1]['c1_review']['trace'] = [{'evidence_reads': [{'doc_id': 3}]}]
        selected, retained = select_findings(deepcopy(self.old), self.previous,
            {'changed_document_codes': ['C']}, self.snapshot, self.task)
        self.assertEqual([row['rule_id'] for row in selected], ['ONE', 'TWO', 'THREE'])
        self.assertEqual(retained, [])

    def test_affected_button_retries_technical_failures_without_rerunning_business_findings(self):
        self.old[0]['c1_review']['service_error'] = 'invalid_sdk_item'
        self.old[1].update(status='fail', risk_level='high')
        self.old[1]['c1_review']['status'] = 'fail'
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            scope = review_scope(self.previous, self.task, self.snapshot, review_mode='affected')
        selected, retained = select_findings(deepcopy(self.old), self.previous, scope, self.snapshot, self.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE'])
        self.assertEqual([row['finding_id'] for row in retained], ['TWO', 'THREE'])
        self.assertEqual(retained[0]['status'], 'fail')

    def test_explicit_instance_does_not_silently_include_other_failed_payment(self):
        self.payment_peers()
        self.old[1]['c1_review']['service_error'] = 'invalid_sdk_item'
        selected, retained = select_findings(deepcopy(self.old), self.previous,
            {'source_run_id': 9, 'finding_ids': ['ONE:PAY-A']}, self.snapshot, self.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE:PAY-A'])
        self.assertEqual([row['finding_id'] for row in retained], ['ONE:PAY-B'])

    def payment_peers(self):
        self.old = [dict(finding_id='ONE:' + payment, rule_id='ONE', status='needs_review',
            transaction_scope={'payment_id': payment}, rule_revision=deepcopy(self.snapshot['rules']['ONE']),
            risk_level='high', resolution={'reason': 'original disposition'},
            c1_review={'status': 'needs_review', 'trace': []},
            reuse_basis={'document_codes': [payment]}) for payment in ('PAY-A', 'PAY-B')]
        self.previous.findings = self.old

    def test_instance_runs_once_and_retains_same_rule_peer_answer_revision_and_disposition(self):
        self.payment_peers()
        self.snapshot['rules']['ONE']['version'] = 2
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            scope = review_scope(self.previous, self.task, self.snapshot, finding_ids=['ONE:PAY-A'])
        current = deepcopy(self.old)
        for row in current:
            row.update(status='pass', risk_level='low', resolution=None,
                       rule_revision=deepcopy(self.snapshot['rules']['ONE']))
        original = deepcopy(self.old)
        with patch('app.business_review.c1_workflow.run_c1', return_value={'calls': []}) as run:
            decision = evaluate_selected(self.task, current, self.previous, scope, self.snapshot, lambda _: True)
        run.assert_called_once()
        self.assertEqual([row['finding_id'] for row in run.call_args.args[1]], ['ONE:PAY-A'])
        for key in ('c1_review', 'rule_revision', 'reuse_basis', 'transaction_scope'):
            self.assertEqual(current[1][key], original[1][key])
        self.assertEqual(current[1]['previous_resolution'], original[1]['resolution'])
        self.assertEqual(current[1]['previous_resolution_run_id'], 9)
        self.assertIsNone(current[1]['resolution'])
        self.assertTrue(current[1]['pending_review'])
        self.assertTrue(current[1]['current_rule_configuration']['pending_review'])
        self.assertEqual(current[1]['reused_from_run_id'], 9)
        self.assertEqual(current[1]['reused_from_input_hash'], 'same')
        self.assertEqual(self.old, original)
        self.assertEqual(decision['partial_review']['requested_finding_ids'], ['ONE:PAY-A'])
        self.assertEqual(decision['partial_review']['retained_finding_ids'], ['ONE:PAY-B'])
        self.assertEqual(decision['partial_review']['pending_rule_ids'], ['ONE'])

    def test_automatic_update_still_selects_old_revision_after_instance_run(self):
        self.payment_peers()
        self.snapshot['rules']['ONE']['version'] = 2
        self.previous.decision_model['rule_settings_snapshot']['versions']['ONE']['version'] = 2
        self.assertEqual(changed_rule_ids(self.previous, self.snapshot), {'ONE'})
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            scope = review_scope(self.previous, self.task, self.snapshot)
        selected, retained = select_findings(deepcopy(self.old), self.previous, scope, self.snapshot)
        self.assertEqual(len(selected), 2)
        self.assertEqual(retained, [])

    def test_unknown_or_stale_instance_is_rejected_instead_of_full_review(self):
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            with self.assertRaises(LookupError):
                review_scope(self.previous, self.task, self.snapshot, finding_ids=['other-case'])
            with self.assertRaises(ValueError):
                review_scope(None, self.task, self.snapshot, finding_ids=['ONE'])
        with patch('app.business_review.service.input_fingerprint', return_value='changed'):
            scope = review_scope(self.previous, self.task, self.snapshot, finding_ids=['ONE'])
            self.assertEqual(scope['finding_ids'], ['ONE'])
            self.assertTrue(scope['input_changed'])

    def test_queued_instance_version_or_membership_drift_never_calls_c1(self):
        scope = {'kind': 'rules', 'source_run_id': 8, 'finding_ids': ['ONE']}
        with patch('app.business_review.c1_workflow.run_c1') as run:
            with self.assertRaises(ValueError):
                evaluate_selected(self.task, deepcopy(self.old), self.previous, scope, self.snapshot, lambda _: True)
            scope['source_run_id'] = 9
            with self.assertRaises(ValueError):
                evaluate_selected(self.task, deepcopy(self.old[1:]), self.previous, scope, self.snapshot, lambda _: True)
        run.assert_not_called()

    def test_instance_request_leaves_other_changed_dependencies_pending(self):
        self.payment_peers()
        selected, retained = select_findings(deepcopy(self.old), self.previous,
            {'source_run_id': 9, 'finding_ids': ['ONE:PAY-A'], 'changed_document_codes': ['PAY-B']},
            self.snapshot, self.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE:PAY-A'])
        self.assertEqual([row['finding_id'] for row in retained], ['ONE:PAY-B'])
        self.assertTrue(retained[0]['pending_review'])
        self.assertEqual(retained[0]['c1_review'], self.old[1]['c1_review'])

    def test_legacy_rule_request_and_supplement_scope_remain_compatible(self):
        self.payment_peers()
        with patch('app.business_review.service.input_fingerprint', return_value='same'):
            scope = review_scope(self.previous, self.task, self.snapshot, ['ONE'])
        selected, retained = select_findings(deepcopy(self.old), self.previous, scope, self.snapshot)
        self.assertEqual(len(selected), 2)
        self.assertEqual(retained, [])
        selected, retained = select_findings(deepcopy(self.old), self.previous,
            {'kind': 'supplement', 'changes': [{'doc_code': 'PAY-A', 'field': 'amount'}]},
            self.snapshot, self.task)
        self.assertEqual([row['finding_id'] for row in selected], ['ONE:PAY-A'])
        self.assertEqual([row['finding_id'] for row in retained], ['ONE:PAY-B'])


class InstanceRunRouteTests(unittest.TestCase):
    """Invoke only the route function; all persistence/execution adapters mocked."""

    def test_get_reports_retained_old_revision_after_instance_rerun(self):
        from app import models
        from app.routers import tasks
        fixture = ScopedRuleReviewTests()
        fixture.setUp()
        fixture.payment_peers()
        task = SimpleNamespace(id=3, task_code='SYNTHETIC', status=models.TaskStatus.TO_RECHECK,
                               documents=[], supplements=[])
        previous = fixture.previous
        previous.created_at = '2026-11-05T21:00:00+08:00'
        previous.advisories = {}
        current = fixture.snapshot['rules']['ONE']
        current.update(version=2, content_hash='two')
        previous.decision_model['rule_settings_snapshot']['versions']['ONE'] = deepcopy(current)
        previous.decision_model['partial_review'] = {'pending_rule_ids': ['ONE']}
        previous.findings[0]['rule_revision'] = deepcopy(current)
        previous.findings[1].update(reused_from_run_id=8, reused_from_input_hash='same')
        db = MagicMock()
        db.execute.return_value.mappings.return_value = []
        with patch.object(tasks, '_get_task', return_value=task), \
             patch.object(tasks, '_require_task_read'), \
             patch('app.business_review.read_projection.review_for_display', return_value=previous), \
             patch('app.business_review.read_digest.input_digest_for_display', return_value='same'), \
             patch('app.rule_management.service.capture_snapshot', return_value=fixture.snapshot), \
             patch.dict('sys.modules', {'app.business_review.execution': SimpleNamespace(
                 latest_execution=MagicMock(return_value={'status': 'completed'}))}), \
             patch.object(tasks.orchestration, 'run_and_persist') as execute, \
             patch('app.business_review.c1_workflow.run_c1') as c1:
            for pending in (['ONE'], None, []):
                with self.subTest(pending=pending):
                    if pending is None:
                        previous.decision_model['partial_review'].pop('pending_rule_ids')
                    else:
                        previous.decision_model['partial_review']['pending_rule_ids'] = pending
                    if pending == []:
                        previous.findings[1]['rule_revision'] = deepcopy(current)
                    original = deepcopy((previous.findings, previous.decision_model))
                    result = tasks.get_business_review('SYNTHETIC', db, SimpleNamespace(id=7))
                    self.assertEqual(result['updated_rule_ids'], [] if pending == [] else ['ONE'])
                    self.assertEqual((previous.findings, previous.decision_model), original)
                    for actual, saved in zip(result['findings'], previous.findings):
                        for key in ('status', 'risk_level', 'resolution', 'rule_revision',
                                    'reused_from_run_id', 'reused_from_input_hash'):
                            self.assertEqual(actual.get(key), saved.get(key))
            execute.assert_not_called()
            c1.assert_not_called()

    def test_instance_contract_and_rejection_before_orchestration(self):
        from fastapi import HTTPException
        from app import models
        from app.routers import tasks
        from app.schemas import BusinessReviewRunIn
        task = SimpleNamespace(id=3, status=models.TaskStatus.TO_RECHECK, documents=[])
        user = SimpleNamespace(id=7)
        previous = SimpleNamespace(id=9, input_hash='saved', findings=[{'finding_id': 'ONE:PAY-A'}],
                                   decision_model={})
        db = MagicMock()
        snapshot = {'rules': {'ONE': {'version': 1, 'content_hash': 'one'}}}
        with patch.object(tasks, '_get_task', return_value=task), \
             patch.object(tasks, '_require_maker_owner') as owner, \
             patch.object(tasks, 'lock_task_inputs', return_value=task), \
             patch.object(tasks, 'latest_review_run', return_value=previous), \
             patch('app.rule_management.service.capture_snapshot', return_value=snapshot), \
             patch('app.business_review.service.input_fingerprint', return_value='saved') as fingerprint, \
             patch.object(tasks.orchestration, 'run_and_persist') as execute, \
             patch.dict('sys.modules', {'app.business_review.execution': SimpleNamespace(
                 latest_execution=MagicMock(return_value={'status': 'queued'}))}), \
             patch('app.business_review.read_projection.compact_run_response', return_value={'run_id': 9}):
            payload = BusinessReviewRunIn(finding_ids=['ONE:PAY-A'])
            result = tasks.run_business_review('SYNTHETIC', payload, db, user)
            owner.assert_called_once_with(task, user)
            self.assertEqual(result['run_id'], 9)
            self.assertEqual(execute.call_args.kwargs['change_scope']['finding_ids'], ['ONE:PAY-A'])
            self.assertEqual(execute.call_args.kwargs['change_scope']['rule_ids'], [])
            execute.reset_mock()
            for payload, digest, expected_status in [
                (BusinessReviewRunIn(finding_ids=['unknown']), 'saved', 422),
            ]:
                fingerprint.return_value = digest
                with self.assertRaises(HTTPException) as error:
                    tasks.run_business_review('SYNTHETIC', payload, db, user)
                self.assertEqual(error.exception.status_code, expected_status)
            execute.assert_not_called()
