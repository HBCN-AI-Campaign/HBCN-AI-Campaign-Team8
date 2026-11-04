"""Isolated formal-mail permissions, immutable versions and local patch retention."""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import Base, get_db
from app.security import get_current_user
from app.business_review.service import input_fingerprint
from app.business_review import read_digest
from app.routers.workbench_mail import router, MailSaveInput, MailReviewInput
from app.workbench_mail_models import WorkbenchMailVersion, WorkbenchMailReview
from app import workbench_mail_service as service
from app.workbench_mail_patch import apply_mail_patch, text_document


class WorkbenchMailTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.db = self.sessions()
        self.maker = models.User(username='maker-mail', display_name='Maker', hashed_password='unused', role=models.Role.OPERATOR)
        self.checker = models.User(username='checker-mail', display_name='Checker', hashed_password='unused', role=models.Role.REVIEWER)
        self.other = models.User(username='other-mail', display_name='Other', hashed_password='unused', role=models.Role.OPERATOR)
        self.db.add_all([self.maker, self.checker, self.other]); self.db.flush()
        self.task = models.ReviewTask(task_code='ISOLATED-MAIL', borrower='Isolated borrower',
            drawdown_currency='CNY', drawdown_amount=100, submitted_by=self.maker.id, status=models.TaskStatus.TO_RECHECK)
        self.db.add(self.task); self.db.flush()
        self.run = self.new_run([{'finding_id': 'gap', 'rule_id': 'gap', 'rule_name': '材料待核',
            'status': 'needs_review', 'reason': '需核对发票', 'requires_resolution': True}])
        self.user = self.maker
        app = FastAPI(); app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close(); self.db.close(); self.engine.dispose()

    def new_run(self, findings):
        run = models.BusinessReviewRun(task_id=self.task.id, input_hash=input_fingerprint(self.task),
            status='needs_review', findings=deepcopy(findings), decision_model={}, advisories={}, created_by=self.maker.id)
        self.db.add(run); self.db.commit()
        return run

    def save(self, version=None, **changes):
        data = dict(expected_version_id=version.id if version else None, expected_review_run_id=self.run.id,
            expected_task_input_hash=input_fingerprint(self.task), recipient='', subject='Isolated subject',
            body='称呼\n\n待核发票\n\n落款', language='zh')
        data.update(changes)
        row = service.save_mail(self.db, self.task, self.maker, MailSaveInput(**data)); self.db.commit()
        return row

    def review(self, version):
        row = service.review_mail(self.db, self.task, self.checker, MailReviewInput(
            expected_version_id=version.id, expected_review_run_id=self.run.id,
            findings_hash=service.facts_hash(service.mail_facts(self.run.findings))))
        self.db.commit(); return row

    def test_patch_keeps_untouched_paragraphs_and_rejects_whole_body_path(self):
        mail = {'subject': 'Original', 'body': 'Dear team,\r\n\r\nPlease supply invoice A.\r\n\r\nConfirm name B.\r\n\r\nRegards,\r\nMaker', 'recipient': 'kept', 'language': 'en'}
        result = apply_mail_patch(mail, [{'op': 'remove', 'path': '/paragraphs/1'}])
        self.assertEqual(result['body'], 'Dear team,\r\n\r\nConfirm name B.\r\n\r\nRegards,\r\nMaker')
        self.assertEqual(result['recipient'], 'kept')
        self.assertEqual(mail['body'], ''.join(text_document(mail)['paragraphs']))
        with self.assertRaises(ValueError):
            apply_mail_patch(mail, [{'op': 'replace', 'path': '/body', 'value': 'A different whole letter'}])

    def test_checker_review_does_not_require_resolving_all_ai_gaps_and_binds_exact_version(self):
        original = self.save(); stamp = self.review(original)
        self.assertEqual(service.assert_mail_reviewed(self.db, self.task, self.run).id, stamp.id)
        edited = self.save(original, body='称呼\n\n经办人补充背景，仍需核实发票\n\n落款')
        self.assertNotEqual(edited.id, original.id)
        with self.assertRaises(ValueError): service.assert_mail_reviewed(self.db, self.task, self.run)
        history = self.client.get(f'/api/tasks/{self.task.task_code}/mail/versions/{original.id}').json()
        self.assertEqual(history['body'], original.body)
        self.assertEqual(history['reviews'][0]['id'], stamp.id)
        self.assertEqual(self.db.query(WorkbenchMailVersion).count(), 2)

    def test_routes_enforce_maker_edit_checker_review_and_task_access(self):
        version = self.save()
        self.user = self.checker
        payload = dict(expected_version_id=version.id, expected_review_run_id=self.run.id,
            expected_task_input_hash=input_fingerprint(self.task), recipient='', subject='x', body='x', language='zh')
        self.assertEqual(self.client.put(f'/api/tasks/{self.task.task_code}/mail', json=payload).status_code, 403)
        self.user = self.maker
        self.assertEqual(self.client.post(f'/api/tasks/{self.task.task_code}/mail/review', json={
            'expected_version_id': version.id, 'expected_review_run_id': self.run.id,
            'findings_hash': version.findings_hash}).status_code, 403)
        self.user = self.other
        self.assertEqual(self.client.get(f'/api/tasks/{self.task.task_code}/mail').status_code, 404)

    def test_ai_failure_and_concurrent_edit_never_overwrite_formal_mail(self):
        original = self.save(); base = service.prepare_mail_snapshot(self.db, self.task)
        self.run = self.new_run([{'finding_id': 'gap', 'rule_id': 'gap', 'status': 'pass', 'reason': '已补发票'}])
        with patch('app.workbench_mail_service.update_mail', return_value={'status': 'failed', 'error': 'SDK failed'}):
            failed = service.plan_mail_update(base, self.run.findings)
        service.apply_planned_update(self.db, self.task, self.run, failed); self.db.commit()
        response = service.mail_response(self.db, self.task, self.maker)
        self.assertEqual(response['sync_status'], 'failed'); self.assertEqual(response['current']['id'], original.id)
        self.assertEqual(response['current']['body'], original.body)
        ready = {**failed, 'status': 'ready', 'content': {**base, 'body': 'new AI text'}}
        edited = self.save(original, body='Maker text saved while SDK worked')
        service.apply_planned_update(self.db, self.task, self.run, ready); self.db.commit()
        self.assertEqual(service.state_and_version(self.db, self.task.id)[1].id, edited.id)
        self.assertEqual(service.state_and_version(self.db, self.task.id)[1].body, edited.body)

    def test_successful_patch_and_same_facts_new_run_invalidate_old_review(self):
        original = self.save(); self.review(original)
        base = service.prepare_mail_snapshot(self.db, self.task)
        self.run = self.new_run(deepcopy(self.run.findings))
        with patch('app.workbench_mail_service.update_mail') as sdk:
            planned = service.plan_mail_update(base, self.run.findings)
        sdk.assert_not_called()
        newer = service.apply_planned_update(self.db, self.task, self.run, planned); self.db.commit()
        self.assertEqual(newer.body, original.body); self.assertEqual(newer.review_run_id, self.run.id)
        with self.assertRaises(ValueError): service.assert_mail_reviewed(self.db, self.task, self.run)
        self.assertEqual(self.db.query(WorkbenchMailReview).count(), 1)
        with self.assertRaises(HTTPException): self.save(original)
        self.db.rollback()

    def test_sync_invalid_patch_preserves_body_and_can_retry_from_same_route(self):
        original = self.save()
        self.run = self.new_run([{'finding_id': 'gap', 'rule_id': 'gap', 'status': 'pass', 'reason': '已核实'}])
        payload = {'expected_version_id': original.id, 'expected_review_run_id': self.run.id,
            'expected_task_input_hash': input_fingerprint(self.task)}
        response = {'items': [{'id': 'workbench_mail_patch', 'value': {'patch': [
            {'op': 'replace', 'path': '/body', 'value': 'whole rewrite'}], 'changes_summary': 'invalid'}}]}
        with patch('app.workbench_mail_patch.run_business_analysis', return_value=response):
            result = self.client.post(f'/api/tasks/{self.task.task_code}/mail/sync', json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['sync_status'], 'failed'); self.assertEqual(result.json()['current']['body'], original.body)
        response['items'][0]['value']['patch'] = [{'op': 'remove', 'path': '/paragraphs/1'}]
        with patch('app.workbench_mail_patch.run_business_analysis', return_value=response):
            result = self.client.post(f'/api/tasks/{self.task.task_code}/mail/sync', json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['sync_status'], 'synced')
        self.assertEqual(result.json()['current']['body'], '称呼\n\n落款')

    def test_mail_read_reuses_validated_digest_and_loads_no_run_or_mail_audit(self):
        version = self.save(); self.review(version)
        expected = service.current_binding(self.db, self.task)[1]
        read_digest._CACHE.clear()
        first = service.mail_response(self.db, self.task, self.maker)
        statements = []
        def capture(connection, cursor, statement, parameters, context, executemany):
            statements.append(statement.lower())
        event.listen(self.engine, 'before_cursor_execute', capture)
        try:
            with patch.object(read_digest, 'input_fingerprint', side_effect=AssertionError('warm read recomputed full digest')), \
                 patch.object(service, 'latest_review_run', side_effect=AssertionError('read loaded full run')), \
                 patch.object(service, 'input_fingerprint', side_effect=AssertionError('read bypassed digest reuse')):
                result = service.mail_response(self.db, self.task, self.maker)
        finally:
            event.remove(self.engine, 'before_cursor_execute', capture)
        self.assertEqual(result, first)
        self.assertEqual(result['current_review'], expected)
        self.assertTrue(result['reviewed'])
        self.assertEqual(result['task_input_hash'], input_fingerprint(self.task))
        selects = '\n'.join(statements)
        for audit_column in ('business_review_runs.decision_model', 'business_review_runs.advisories',
                             'workbench_mail_versions.source_findings', 'workbench_mail_versions.ai_receipt',
                             'workbench_mail_versions.patch'):
            self.assertNotIn(audit_column, selects)
        history = next(statement for statement in statements if 'from workbench_mail_versions' in statement
                       and 'workbench_mail_versions.task_id =' in statement)
        self.assertNotIn('workbench_mail_versions.body', history)

    def test_mail_read_keeps_raw_facts_hash_and_invalidates_changed_findings_or_input(self):
        version = self.save(); self.review(version)
        original = service.mail_response(self.db, self.task, self.maker)
        self.assertEqual(original['sync_status'], 'synced')
        changed = deepcopy(self.run.findings)
        changed[0]['reason'] = 'Updated stored finding'
        changed[0]['c1_review'] = {'service_error': 'Local execution gap', 'trace': [{'large': 'audit'}]}
        self.run.findings = changed
        self.db.commit()
        result = service.mail_response(self.db, self.task, self.maker)
        self.assertEqual(result['current_review'], service.current_binding(self.db, self.task)[1])
        self.assertEqual(result['sync_status'], 'not_synced')
        self.assertFalse(result['reviewed'])
        self.assertNotEqual(result['current_review']['findings_hash'], original['current_review']['findings_hash'])
        self.task.borrower = 'Updated current case input'
        self.db.commit()
        result = service.mail_response(self.db, self.task, self.maker)
        self.assertFalse(result['current_review']['is_current'])
        self.assertNotEqual(result['task_input_hash'], original['task_input_hash'])
        self.assertEqual(result['task_input_hash'], input_fingerprint(self.task))


if __name__ == '__main__': unittest.main()
