"""Current field proof retires only identified historical SDK errors, offline."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import models
from app.business_review.scoped_review import _retire_resolved_field_errors, evaluate_selected
from app.business_review.resume_failed import evaluate_failed
from app.business_review.service import archive_review_task, initial_review_incomplete
from app.business_review.verifications import _binding
from app.parsing.pipeline import _field_resolution_basis, field_resolution_definitions


class HistoricalFieldErrorTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex', 'socket.create_connection'):
            guard = patch(target, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start()
            self.addCleanup(guard.stop)
        self.doc = SimpleNamespace(id=1, doc_code='CASE-FOL', type_code='FACILITY_LETTER',
            pdf_file='synthetic.pdf', field_sources={}, field_verifications=[], fields={
                'commitment': 'Old nonempty value', 'interest_period': 'Old second value',
                '_parsing': {'run_id': 'parse-original', 'source_doc_code': 'SOURCE-FOL',
                             'source_sha256': 'original-sha', 'fields': {}}})
        self.doc.fields['_parsing_current'] = deepcopy(self.doc.fields['_parsing'])
        self.task = SimpleNamespace(id=1, documents=[self.doc], status=models.TaskStatus.TO_RECHECK)
        self.errors = [dict(id='SOURCE-FOL:' + key, code='SDK_FIELD_RESOLUTION_ITEM_ERROR')
                       for key in ('commitment', 'interest_period')]
        self.snapshot = {'snapshot_hash': 'rules', 'rules': {
            key: dict(version=1, content_hash=key) for key in ('ONE', 'TWO')}}
        self.findings = [dict(finding_id=key, rule_id=key, status='pass', requires_resolution=False,
            c1_review={'status': 'pass'}, reuse_basis={'document_codes': ['CASE-FOL']})
            for key in ('ONE', 'TWO')]
        self.previous = SimpleNamespace(id=7, input_hash='same', findings=deepcopy(self.findings),
            decision_model={'status': 'partial', 'field_resolution': {
                'status': 'partial_error', 'errors': deepcopy(self.errors)}, 'rule_settings_snapshot': {
                'status': 'recorded', 'snapshot_hash': 'rules', 'versions': deepcopy(self.snapshot['rules'])}})

    def verify(self, key='commitment', status='confirmed'):
        row = SimpleNamespace(id=len(self.doc.field_verifications) + 1, field_key=key, status=status)
        self.doc.field_verifications.append(row)
        self.doc.fields.setdefault('_field_verification_bindings', {})[str(row.id)] = _binding(self.doc, key)

    def sdk_success(self, key='commitment'):
        current = self.doc.fields['_parsing_current']
        machine = dict(key=key, value='New SDK value', value_origin='ai', ai_resolution_applied=True,
                       ai_resolution={'reason': 'Current response'})
        document = {**current, 'doc_code': 'SOURCE-FOL', 'type_code': 'FACILITY_LETTER'}
        machine['ai_resolution_basis'] = _field_resolution_basis(
            document, machine, field_resolution_definitions('FACILITY_LETTER')[key])
        current['fields'][key] = {'machine': machine}
        current.setdefault('field_resolution', {}).setdefault('applied_ids', []).append('SOURCE-FOL:' + key)
        return machine

    def retire(self):
        before = deepcopy(self.previous.decision_model)
        decision = deepcopy(before)
        _retire_resolved_field_errors(self.task, decision, self.previous.id)
        self.assertEqual(self.previous.decision_model, before)
        return decision['field_resolution']

    def test_nonempty_old_values_alone_do_not_resolve_errors(self):
        self.assertEqual(self.retire()['errors'], self.errors)

    def test_current_bound_human_proof_retires_one_error_and_records_origin(self):
        self.verify()
        resolution = self.retire()
        self.assertEqual(resolution['errors'], self.errors[1:])
        self.assertEqual(resolution['resolved_errors'][0]['error'], self.errors[0])
        self.assertEqual(resolution['resolved_errors'][0]['source_run_id'], 7)
        self.assertEqual(resolution['resolved_errors'][0]['basis'], 'current_human_verification')

    def test_expired_verification_or_replaced_source_does_not_resolve(self):
        self.verify()
        self.doc.fields['commitment'] = 'Changed since confirmation'
        self.assertEqual(self.retire()['errors'], self.errors)
        self.verify()
        self.doc.fields['_parsing_current']['source_sha256'] = 'different-source'
        self.assertEqual(self.retire()['errors'], self.errors)

    def test_ambiguous_source_identity_does_not_resolve(self):
        self.verify()
        self.task.documents.append(deepcopy(self.doc))
        self.assertEqual(self.retire()['errors'], self.errors)

    def test_current_sdk_success_is_validated_against_definition_and_source(self):
        machine = self.sdk_success()
        self.assertEqual(self.retire()['errors'], self.errors[1:])
        machine['ai_resolution_basis']['definition_sha256'] = 'stale-definition'
        self.assertEqual(self.retire()['errors'], self.errors)

    def test_old_sdk_success_cannot_hide_a_new_failure(self):
        machine = self.sdk_success()
        current = self.doc.fields['_parsing_current']
        current['field_resolution']['errors'] = [deepcopy(self.errors[0])]
        self.assertEqual(self.retire()['errors'], self.errors)
        current['field_resolution']['errors'] = []
        machine['resolution_error'] = deepcopy(self.errors[0])
        self.assertEqual(self.retire()['errors'], self.errors)

    def test_missing_applied_or_source_basis_is_not_a_current_sdk_success(self):
        machine = self.sdk_success()
        basis = machine.pop('ai_resolution_basis')
        self.assertEqual(self.retire()['errors'], self.errors)
        machine['ai_resolution_basis'] = basis
        self.doc.fields['_parsing_current']['field_resolution']['applied_ids'] = []
        self.assertEqual(self.retire()['errors'], self.errors)

    def test_unknown_document_source_context_errors_are_preserved(self):
        self.verify()
        unchanged = [dict(code='SDK_FIELD_RESOLUTION_UNAVAILABLE', doc_code='SOURCE-FOL'),
            dict(id='SOURCE-FOL:commitment', code='SOURCE_BINDING_MISMATCH'),
            dict(id='SOURCE-FOL:commitment', code='FIELD_SOURCE_CONTEXT_UNAVAILABLE'),
            dict(id='SOURCE-FOL:commitment', code='UNKNOWN_TECHNICAL_ERROR'),
            dict(id='OTHER:commitment', code='SDK_FIELD_RESOLUTION_ITEM_ERROR'), 'opaque legacy error']
        self.previous.decision_model['field_resolution']['errors'] += deepcopy(unchanged)
        self.assertEqual(self.retire()['errors'], [self.errors[1], *unchanged])

    def run_review(self, mode):
        before = deepcopy(self.previous)
        def sdk(task, findings, *args, **kwargs):
            for row in findings:
                row.update(status='pass', requires_resolution=False, c1_review={'status': 'pass'})
            return {'calls': [], 'runs': []}
        with patch('app.business_review.c1_workflow.run_c1', side_effect=sdk), \
             patch('app.business_review.service.input_fingerprint', return_value='same'):
            if mode == 'selected':
                findings = deepcopy(self.findings)
                decision = evaluate_selected(self.task, findings, self.previous,
                    {'finding_ids': ['ONE'], 'source_run_id': 7}, self.snapshot, lambda _: True)
            else:
                findings, decision = evaluate_failed(self.task, self.previous,
                    {'source_run_id': 7, 'rule_snapshot_hash': 'rules'}, self.snapshot)
        self.assertEqual(self.previous.__dict__, before.__dict__)
        return SimpleNamespace(id=8, findings=findings, decision_model=decision)

    def test_partial_review_and_failed_resume_keep_unresolved_error_and_archive_constraint(self):
        self.verify()
        self.previous.findings[0]['c1_review']['service_error'] = 'old-review-failure'
        for mode in ('selected', 'failed'):
            with self.subTest(mode=mode):
                run = self.run_review(mode)
                self.assertEqual(run.decision_model['field_resolution']['errors'], self.errors[1:])
                self.assertTrue(initial_review_incomplete(run))
                with patch('app.business_review.service._lock_current_run', return_value=run), \
                     patch('app.business_review.rule_settings.current_configuration_findings', return_value=run.findings), \
                     patch('app.workbench_mail_service.assert_mail_reviewed') as mail:
                    with self.assertRaisesRegex(ValueError, 'AI初审尚未完整执行'):
                        archive_review_task(Mock(), self.task, run, actor=SimpleNamespace(id=1), comment='')
                    mail.assert_not_called()

    def test_all_field_errors_resolved_removes_only_old_technical_incompleteness(self):
        self.verify()
        self.sdk_success('interest_period')
        self.previous.findings[0]['c1_review']['service_error'] = 'old-review-failure'
        for mode in ('selected', 'failed'):
            with self.subTest(mode=mode):
                run = self.run_review(mode)
                self.assertEqual(run.decision_model['field_resolution']['errors'], [])
                self.assertEqual(run.decision_model['field_resolution']['status'], 'completed')
                self.assertFalse(initial_review_incomplete(run))

    def test_absent_and_masked_clear_sdk_error_but_keep_missing_evidence_finding(self):
        for status in ('absent_in_source', 'masked_in_source'):
            with self.subTest(status=status):
                self.doc.fields['commitment'] = None
                self.verify(status=status)
                self.previous.findings[1].update(status='needs_review', requires_resolution=True,
                    completion_cause='required_evidence_missing', why='Original evidence is missing',
                    c1_review={'status': 'needs_review'})
                run = self.run_review('selected')
                self.assertEqual(run.decision_model['field_resolution']['errors'], self.errors[1:])
                self.assertEqual(run.findings[1]['completion_cause'], 'required_evidence_missing')
                self.assertEqual(run.findings[1]['why'], 'Original evidence is missing')

    def test_saved_new_run_keeps_other_error_and_old_run_audit(self):
        from app.business_review.orchestration import prepare_review_snapshot, persist_snapshot_review
        from app.business_review.verifications import record
        from tests import test_workbench_mail as fixtures
        f = fixtures.WorkbenchMailTests(methodName='runTest')
        f.setUp()
        self.addCleanup(f.tearDown)
        doc = models.Document(task_id=f.task.id, doc_code=self.doc.doc_code,
            type_code=models.DocumentType.FACILITY_LETTER, fields=deepcopy(self.doc.fields), field_sources={})
        f.task.documents.append(doc)
        f.db.flush()
        record(f.db, task=f.task, doc_id=doc.id, field_key='commitment',
               status=models.VerificationStatus.CONFIRMED, actor=f.maker)
        f.run.decision_model = deepcopy(self.previous.decision_model)
        f.run.findings = deepcopy(self.findings)
        from app.business_review.service import input_fingerprint
        f.run.input_hash = input_fingerprint(f.task)
        f.db.commit()
        original_errors = deepcopy(f.run.decision_model['field_resolution']['errors'])
        detached, digest, previous = prepare_review_snapshot(f.db, f.task)
        findings = deepcopy(previous.findings)
        with patch('app.business_review.c1_workflow.run_c1', return_value={'calls': [], 'runs': []}):
            decision = evaluate_selected(detached, findings, previous,
                {'finding_ids': ['ONE'], 'source_run_id': previous.id}, self.snapshot, lambda _: True)
        persist_snapshot_review(f.db, detached, digest, previous, [], (findings, decision), f.maker.id)
        f.db.commit()
        latest = f.db.query(models.BusinessReviewRun).order_by(models.BusinessReviewRun.id.desc()).first()
        self.assertNotEqual(latest.id, f.run.id)
        self.assertEqual(latest.decision_model['field_resolution']['errors'], self.errors[1:])
        self.assertTrue(initial_review_incomplete(latest))
        f.db.refresh(f.run)
        self.assertEqual(f.run.decision_model['field_resolution']['errors'], original_errors)
        self.assertEqual(latest.decision_model['field_resolution']['resolved_errors'][0]['source_run_id'], f.run.id)


if __name__ == '__main__':
    unittest.main()
