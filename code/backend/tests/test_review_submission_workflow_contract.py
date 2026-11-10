"""Isolated workflow evidence: real queue adapter and state transitions, no AI/OCR."""
import unittest
from unittest.mock import patch

from tests import test_execution_state_contract as state_fixtures


class ReviewSubmissionWorkflowContractTests(unittest.TestCase):
    def setUp(self):
        from app import workbench_mail_models  # Register tables before create_all.
        state_fixtures.ExecutionStateContractTests.setUp(self)

    def make_task(self, db, status):
        from app import models
        task = models.ReviewTask(task_code='SYNTHETIC-' + status.value, borrower='Isolated borrower',
            drawdown_currency='USD', submitted_by=101, association_confirmation_required=False,
            status=status)
        db.add(task)
        db.flush()
        return task

    def test_completed_idempotent_request_neither_submits_nor_unsubmits_task(self):
        from app import models
        from app.business_review.execution import enqueue_review
        for original in (models.TaskStatus.AI_REVIEWING, models.TaskStatus.TO_RECHECK):
            with self.subTest(original=original), self.sessions() as db, \
                 patch('app.rule_management.service.capture_snapshot', return_value={
                    'snapshot_hash': 'synthetic-rules', 'rules': {}, 'versions': {}}), \
                 patch('app.business_review.incremental.code_version', return_value='synthetic-code'):
                task = self.make_task(db, original)
                queued = enqueue_review(db, task, 101, advance_stage=True)
                self.queue_app.connector.jobs[queued.job_id]['status'] = 'succeeded'
                task.status = original  # State immediately before a duplicate completed request.
                repeated = enqueue_review(db, task, 101, advance_stage=True)
                self.assertEqual(repeated.id, queued.id)
                self.assertEqual(task.status, original)
                db.rollback()

    def test_note_on_finished_ai_keeps_results_and_requires_explicit_submission(self):
        from app import models
        from app.business_review.service import input_fingerprint
        from app.routers.tasks import supplement_task
        from app.schemas import SupplementIn
        with self.sessions() as db:
            task = self.make_task(db, models.TaskStatus.AI_REVIEWING)
            digest = input_fingerprint(task)
            run = models.BusinessReviewRun(task_id=task.id, input_hash=digest, status='completed',
                findings=[], decision_model={'rule_settings_snapshot': {'snapshot_hash': 'same'}})
            db.add(run)
            db.commit()
            with patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'), \
                 patch('app.rule_management.service.capture_snapshot', return_value={'snapshot_hash': 'same'}), \
                 patch('app.business_review.orchestration.run_and_persist') as ai:
                receipt = supplement_task(task.task_code, SupplementIn(note='补充说明', input_digest=digest),
                    db=db, user=db.get(models.User, 101))
            self.assertEqual(receipt.status, 'ai_reviewing')
            self.assertEqual(db.query(models.BusinessReviewRun).filter_by(task_id=task.id).count(), 1)
            ai.assert_not_called()

    def test_completed_worker_still_requires_explicit_submission_before_archive(self):
        from app import models
        from app.business_review.execution import enqueue_review, _execute
        from app.business_review.service import archive_review_task, input_fingerprint
        from app.routers.tasks import submit_for_review
        from app.schemas import SubmitReviewIn

        with self.sessions() as db:
            db.add(models.User(id=103, username='submission-reviewer', display_name='Reviewer',
                               hashed_password='synthetic', role=models.Role.REVIEWER, is_active=True))
            task = models.ReviewTask(task_code='SYNTHETIC-SUBMIT', borrower='Isolated borrower',
                drawdown_currency='USD', submitted_by=101, association_confirmation_required=False,
                status=models.TaskStatus.PENDING)
            db.add(task)
            db.commit()
            task_id = task.id
            with patch('app.rule_management.service.capture_snapshot', return_value={
                    'snapshot_hash': 'synthetic-rules', 'rules': {}, 'versions': {}}), \
                 patch('app.business_review.incremental.code_version', return_value='synthetic-code'):
                queued = enqueue_review(db, task, 101, advance_stage=True)
                request = {key: getattr(queued, key) for key in
                    ('id', 'task_id', 'stage', 'input_version', 'payload', 'result')}
                db.commit()
                self.assertEqual(task.status, models.TaskStatus.AI_REVIEWING)

        def prepare(db, task):
            return task, input_fingerprint(task), None

        def save_synthetic_ai_receipt(db, task, digest, previous, results, evaluation, actor_id,
                                      **kwargs):
            db.add(models.BusinessReviewRun(task_id=task.id, input_hash=digest, status='completed',
                findings=[{'finding_id': 'SYNTHETIC-PASS', 'rule_id': 'SYNTHETIC-PASS',
                    'rule_name': 'Synthetic source comparison', 'status': 'pass',
                    'requires_resolution': False}],
                decision_model={'status': 'completed'}, created_by=actor_id))
            db.flush()

        with patch('app.business_review.execution.SessionLocal', self.sessions), \
             patch('app.business_review.orchestration.prepare_review_snapshot', side_effect=prepare), \
             patch('app.business_review.orchestration.evaluate_snapshot', return_value=([], ([], {}), None)), \
             patch('app.business_review.orchestration.persist_snapshot_review', side_effect=save_synthetic_ai_receipt), \
             patch('app.execution.progress.report_progress'):
            _execute(request)

        with self.sessions() as db:
            task = db.get(models.ReviewTask, task_id)
            run = db.query(models.BusinessReviewRun).filter_by(task_id=task_id).one()
            self.assertEqual(task.status, models.TaskStatus.AI_REVIEWING)
            self.assertIsNone(task.assigned_reviewer_id)
            self.assertFalse(task.needs_recheck)
            with self.assertRaisesRegex(ValueError, '任务尚未进入审核人复核环节'):
                archive_review_task(db, task, run, actor=db.get(models.User, 103), comment='')

            # Existing explicit submission, formal mail review and archive form one chain.
            submitted = submit_for_review('SYNTHETIC-SUBMIT', SubmitReviewIn(reviewer_id=103),
                db=db, user=db.get(models.User, 101))
            self.assertEqual(submitted.status, 'to_recheck')
            self.assertEqual(submitted.assigned_reviewer_id, 103)
            from app import workbench_mail_service as mail
            from app.routers.workbench_mail import MailSaveInput, MailReviewInput
            from app.routers.tasks import complete_task
            from app.schemas import StatusAction
            version = mail.save_mail(db, task, db.get(models.User, 101), MailSaveInput(
                expected_version_id=None, expected_review_run_id=run.id,
                expected_task_input_hash=input_fingerprint(task), recipient='',
                subject='Synthetic review', body='Synthetic original results', language='zh'))
            db.commit()
            with self.assertRaisesRegex(ValueError, '经checker明确复核'):
                archive_review_task(db, task, run, actor=db.get(models.User, 103), comment='')
            mail.review_mail(db, task, db.get(models.User, 103), MailReviewInput(
                expected_version_id=version.id, expected_review_run_id=run.id,
                findings_hash=mail.facts_hash(mail.mail_facts(run.findings))))
            db.commit()
            archived = complete_task(task.task_code, StatusAction(comment='已复核'),
                db=db, user=db.get(models.User, 103))
            self.assertEqual(archived.status, 'completed')


if __name__ == '__main__':
    unittest.main()
