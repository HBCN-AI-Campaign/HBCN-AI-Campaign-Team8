"""Isolated retry/disposition handoff; no OCR, network or business database."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models, workbench_mail_models  # Register existing mail tables before isolated create_all.
from app.database import Base
from app.business_review.c1 import VERSION
from app.business_review.orchestration import prepare_review_snapshot, persist_snapshot_review
from app.business_review.resume_failed import evaluate_failed
from app.business_review.service import input_fingerprint, record_resolution, run_response


class ResumeDispositionRegressionTests(unittest.TestCase):
    def retry(self, status='fail', service_error=None):
        engine = create_engine('sqlite:///:memory:')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            actor = models.User(username='isolated-reviewer', display_name='隔离审核人',
                hashed_password='unused', role=models.Role.REVIEWER)
            task = models.ReviewTask(task_code='ISOLATED-RETRY', borrower='Synthetic',
                drawdown_currency='USD', status=models.TaskStatus.AI_REVIEWING)
            db.add_all([actor, task])
            db.flush()
            snapshot = {'snapshot_hash': 'f' * 64, 'rules': {}}
            original = dict(raw_status='warn', status='needs_review', why='Synthetic condition',
                            automation_blocked=False, completion_cause=None)
            failed = dict(finding_id='A', rule_id='A', tier='c1_initial_review',
                requires_resolution=True, hard_rule_difference=False,
                **original, rule_result_before_c1=deepcopy(original),
                c1_review={'status': 'needs_review', 'service_error': 'sdk_failed', 'reason': 'Unavailable'})
            # A real earlier saved run supplies the provenance carried by a
            # failed item retained during a different partial rerun.
            base = models.BusinessReviewRun(task_id=task.id, input_hash=input_fingerprint(task),
                status='needs_review', findings=[deepcopy(failed)], advisories={}, decision_model={})
            db.add(base)
            db.flush()
            failed.update(reused_from_run_id=base.id, reused_from_input_hash=base.input_hash,
                          reused_from_task_version=base.input_hash)
            peer = dict(finding_id='A__PAY-B', rule_id='A', tier='c1_initial_review',
                requires_resolution=True, hard_rule_difference=False, **original,
                transaction_scope={'scope_id':'payment:B', 'document_ids':[]},
                c1_review={'status':'needs_review', 'reason':'Independent business question'})
            old = models.BusinessReviewRun(task_id=task.id, input_hash=input_fingerprint(task),
                status='needs_review', findings=[failed,peer], advisories={},
                decision_model={'status':'partial', 'version':VERSION,
                    'rule_settings_snapshot': {'status':'recorded', **snapshot}})
            db.add(old)
            db.commit()
            # The current service permits recording a note while execution is
            # incomplete; that note is not approval of a later unseen verdict.
            record_resolution(db, task, old, finding_id='A', action='acknowledge',
                              reason='已记录本次待核实情况', actor=actor)
            record_resolution(db, task, old, finding_id='A__PAY-B', action='acknowledge',
                              reason='另一支付项已独立核实', actor=actor)
            db.commit()
            old_id = old.id
            old_findings = deepcopy(old.findings)
            detached, digest, previous = prepare_review_snapshot(db, task)
            scope = {'source_run_id': previous.id, 'rule_snapshot_hash': snapshot['snapshot_hash']}
            output = {'status':status, 'stage':'sdk', 'reason':'Newly confirmed business mismatch'}
            if service_error:
                output['service_error'] = service_error
            with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                 patch('app.business_review.c1_workflow.C1Client', return_value=SimpleNamespace(calls=[])), \
                 patch('app.business_review.c1_rule_review.C1Client', return_value=SimpleNamespace(calls=[])), \
                 patch('app.business_review.c1_rule_review.decide', return_value={'items': {'A':output}}) as sdk:
                evaluation = evaluate_failed(detached, previous, scope, snapshot)
            self.assertEqual(sdk.call_count, 1)
            self.assertEqual([question.id for question in sdk.call_args.args[1]], ['A'])
            persist_snapshot_review(db, detached, digest, previous, [], evaluation, actor.id)
            db.commit()
            latest = db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(
                models.BusinessReviewRun.id.desc()).first()
            self.assertEqual(db.get(models.BusinessReviewRun, old_id).findings, old_findings)
            self.assertEqual(previous.findings, old_findings)
            return deepcopy(latest.findings), latest.status, run_response(latest, task), old_findings, old_id

    def test_new_retry_failure_requires_its_own_disposition(self):
        findings, status, response, _, _ = self.retry()
        row = findings[0]
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(status, 'needs_review')
        self.assertEqual(response['status'], 'needs_review')
        self.assertIsNone(row.get('resolution'))
        self.assertEqual(row['previous_resolution']['reason'], '已记录本次待核实情况')
        self.assertTrue(row['resolution_review_required'])
        for key in ('reused_from_run_id', 'reused_from_input_hash', 'reused_from_task_version'):
            self.assertNotIn(key, row)

    def test_repeated_technical_failure_stays_retryable_without_effective_old_disposition(self):
        findings, status, response, _, _ = self.retry('needs_review', 'sdk_failed_again')
        self.assertEqual(status, 'needs_review')
        self.assertTrue(response['retryable'])
        self.assertIsNone(findings[0].get('resolution'))
        self.assertEqual(findings[0]['previous_resolution']['reason'], '已记录本次待核实情况')
        self.assertEqual(findings[0]['c1_review']['service_error'], 'sdk_failed_again')

    def test_same_rule_peer_retains_its_disposition_and_complete_saved_result(self):
        findings, _, _, old_findings, old_id = self.retry()
        retained = findings[1]
        self.assertEqual(retained['reused_from_run_id'], old_id)
        without_provenance = {key:value for key,value in retained.items()
                              if key not in {'reused_from_run_id','reused_from_input_hash'}}
        self.assertEqual(without_provenance, old_findings[1])
        self.assertEqual(retained['resolution']['reason'], '另一支付项已独立核实')


if __name__ == '__main__':
    unittest.main()
