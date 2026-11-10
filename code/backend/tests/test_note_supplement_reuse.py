"""Note-only supplements preserve the reviewed version; real edits still re-run."""
import unittest
from unittest.mock import patch

from app import models
from app.business_review.service import input_fingerprint
from app.business_review.supplements import supplement_input_digest
from app.routers.tasks import router
from app.workbench_mail_models import WorkbenchMailVersion, WorkbenchMailReview
from tests import test_workbench_mail as fixtures


class NoteSupplementTests(unittest.TestCase):
    new_run = fixtures.WorkbenchMailTests.new_run
    save = fixtures.WorkbenchMailTests.save
    review = fixtures.WorkbenchMailTests.review
    tearDown = fixtures.WorkbenchMailTests.tearDown

    def setUp(self):
        fixtures.WorkbenchMailTests.setUp(self)
        self.client.app.include_router(router)
        self.run.decision_model = {'rule_settings_snapshot': {'snapshot_hash': 'same-rules'}}
        self.db.commit()

    def submit(self, **changes):
        returned = self.client.post(f'/api/tasks/{self.task.task_code}/return',
                                    json={'comment': '请补充核对说明'})
        self.assertEqual(returned.status_code, 200, returned.text)
        payload = {'note': '未补新材料，未改变原件事实',
                   'input_digest': supplement_input_digest(self.task), **changes}
        return self.client.post(f'/api/tasks/{self.task.task_code}/supplement', json=payload)

    def test_note_preserves_current_run_mail_and_review_without_execution(self):
        mail = self.save()
        stamp = self.review(mail)
        original_hash = self.run.input_hash
        with patch('app.rule_management.service.capture_snapshot', return_value={'snapshot_hash': 'same-rules'}), \
             patch('app.business_review.orchestration.run_and_persist') as execute:
            result = self.submit()
        self.assertEqual(result.status_code, 200, result.text)
        execute.assert_not_called()
        self.assertEqual(self.db.query(models.BusinessReviewRun).count(), 1)
        self.assertEqual(self.run.input_hash, original_hash)
        self.assertEqual(self.db.query(WorkbenchMailVersion).one().id, mail.id)
        self.assertEqual(self.db.query(WorkbenchMailReview).one().id, stamp.id)
        # Return/re-supply does not implicitly submit final review again.
        self.assertEqual(self.task.status, models.TaskStatus.PENDING)
        self.assertFalse(self.task.needs_recheck)
        supplement = self.db.query(models.Supplement).one()
        self.assertEqual(supplement.supplement_type, 'note')
        event = self.db.query(models.BusinessReviewEvent).filter_by(action='supplement').one()
        self.assertEqual(event.detail['changes'], [])
        self.assertEqual(event.detail['reused_run_id'], self.run.id)
        self.assertFalse(event.detail['review_pending'])

    def test_real_field_change_still_submits_existing_scoped_review(self):
        document = models.Document(task=self.task, doc_code='DD1',
            type_code=models.DocumentType.DRAWDOWN_INSTRUCTION, fields={'purpose': '原用途'})
        self.db.add(document)
        self.db.flush()
        self.run.input_hash = input_fingerprint(self.task)
        self.db.commit()
        with patch('app.business_review.orchestration.run_and_persist') as execute:
            result = self.submit(field_updates=[{'doc_code': 'DD1', 'field_key': 'purpose', 'value': '更正用途'}])
        self.assertEqual(result.status_code, 200, result.text)
        execute.assert_called_once()
        scope = execute.call_args.kwargs['change_scope']
        self.assertEqual(scope['kind'], 'supplement')
        self.assertEqual(scope['changes'][0]['field'], 'purpose')
        self.assertEqual(document.fields['purpose'], '更正用途')
        self.assertEqual(self.db.query(models.Supplement).one().supplement_type, 'field')


if __name__ == '__main__':
    unittest.main()
