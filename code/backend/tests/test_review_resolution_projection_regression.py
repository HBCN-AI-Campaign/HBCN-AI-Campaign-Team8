"""Isolated review write/read seam; no paid models, OCR or real business rows."""
from copy import deepcopy
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models, workbench_mail_models  # Register existing mail tables for create_all.
from app.database import Base
from app.business_review.orchestration import prepare_review_snapshot, persist_snapshot_review
from app.business_review.read_projection import compact_run_response, review_for_display
from app.business_review.service import input_fingerprint, record_resolution, run_response


class ResolutionProjectionRegressionTests(unittest.TestCase):
    def test_real_reaudit_history_stays_actionable_in_write_and_get_receipts(self):
        for verdict in ('pass', 'not_applicable'):
            with self.subTest(verdict=verdict):
                engine = create_engine('sqlite:///:memory:')
                try:
                    Base.metadata.create_all(engine)
                    with Session(engine) as db:
                        actor = models.User(username='isolated-reviewer', display_name='隔离审核人',
                            hashed_password='unused', role=models.Role.REVIEWER)
                        task = models.ReviewTask(task_code='ISOLATED-READ', borrower='Synthetic',
                            drawdown_currency='USD', status=models.TaskStatus.AI_REVIEWING)
                        db.add_all([actor, task])
                        db.flush()
                        old = models.BusinessReviewRun(task_id=task.id, input_hash=input_fingerprint(task),
                            status='needs_review', advisories={}, decision_model={'status':'completed'},
                            findings=[dict(finding_id='A', rule_id='A', tier='c1_initial_review',
                                status='needs_review', requires_resolution=True,
                                c1_review={'status':'needs_review', 'reason':'Original business doubt'})])
                        db.add(old)
                        db.commit()
                        record_resolution(db, task, old, finding_id='A', action='acknowledge',
                            reason='已复核原结论', actor=actor)
                        db.commit()
                        old_findings = deepcopy(old.findings)
                        detached, digest, previous = prepare_review_snapshot(db, task)
                        # The model boundary returns a different new conclusion.
                        finding = dict(finding_id='A', rule_id='A', tier='c1_initial_review',
                            status=verdict, requires_resolution=False, completion_cause=None,
                            c1_review={'status':verdict, 'reason':'New independent review'})
                        persist_snapshot_review(db, detached, digest, previous, [],
                            ([finding], {'status':'completed'}), actor.id)
                        db.commit()
                        latest = db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(
                            models.BusinessReviewRun.id.desc()).first()
                        self.assertTrue(latest.findings[0]['resolution_review_required'])
                        self.assertTrue(latest.findings[0]['requires_resolution'])
                        self.assertEqual(latest.status, 'needs_review')
                        response = compact_run_response(latest, task)
                        displayed = review_for_display(db, task.id)
                        get_receipt = run_response(displayed, task)
                        self.assertEqual((response['findings'][0]['requires_resolution'],
                                          get_receipt['status'],
                                          get_receipt['findings'][0]['requires_resolution']),
                                         (True, 'needs_review', True))
                        self.assertEqual(old.findings, old_findings)
                        persisted = deepcopy(latest.findings)
                        db.expire(latest, ['findings'])
                        self.assertEqual(latest.findings, persisted)
                        # Existing disposition completes the same current item;
                        # the read fix must not leave a new permanent blocker.
                        record_resolution(db, task, latest, finding_id='A', action='acknowledge',
                            reason='已核实本轮改判依据', actor=actor)
                        db.commit()
                        after = compact_run_response(latest, task)
                        self.assertEqual(after['status'], 'ready_for_approval')
                        self.assertFalse(after['findings'][0]['resolution_review_required'])
                        self.assertFalse(after['findings'][0]['requires_resolution'])
                finally:
                    engine.dispose()

if __name__ == '__main__':
    unittest.main()
