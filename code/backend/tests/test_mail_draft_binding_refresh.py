"""Isolated mail preconditions versus the saved draft's actual review basis."""
import unittest

from fastapi import HTTPException

from tests import test_workbench_mail as mail_fixtures
from app import workbench_mail_service as service
from app.business_review.service import input_fingerprint
from app.routers.workbench_mail import MailSaveInput, MailReviewInput


class MailDraftBindingRefreshTests(unittest.TestCase):
    def test_current_request_binding_saves_old_basis_without_claiming_new_review_sync(self):
        fixture = mail_fixtures.WorkbenchMailTests(methodName='runTest')
        fixture.setUp()
        try:
            original = fixture.save()
            previous_run_id = original.review_run_id
            newer = fixture.new_run([{'finding_id': 'gap', 'rule_id': 'gap',
                'status': 'pass', 'reason': 'Synthetic newly resolved finding'}])
            payload = dict(expected_version_id=original.id, expected_review_run_id=previous_run_id,
                expected_task_input_hash=input_fingerprint(fixture.task), recipient=original.recipient,
                subject=original.subject, body='Maker unsaved wording', language=original.language)
            with self.assertRaises(HTTPException) as rejected:
                service.save_mail(fixture.db, fixture.task, fixture.maker, MailSaveInput(**payload))
            self.assertEqual(rejected.exception.status_code, 409)

            payload['expected_review_run_id'] = newer.id
            saved = service.save_mail(fixture.db, fixture.task, fixture.maker, MailSaveInput(**payload))
            fixture.db.commit()
            self.assertEqual(saved.body, 'Maker unsaved wording')
            self.assertEqual(saved.review_run_id, previous_run_id)
            self.assertEqual(saved.findings_hash, original.findings_hash)
            response = service.mail_response(fixture.db, fixture.task, fixture.maker)
            self.assertNotEqual(response['sync_status'], 'synced')
            self.assertFalse(response['reviewed'])
            with self.assertRaises(HTTPException) as unreviewable:
                service.review_mail(fixture.db, fixture.task, fixture.checker, MailReviewInput(
                    expected_version_id=saved.id, expected_review_run_id=newer.id,
                    findings_hash=service.facts_hash(service.mail_facts(newer.findings))))
            self.assertEqual(unreviewable.exception.status_code, 409)
        finally:
            fixture.tearDown()
