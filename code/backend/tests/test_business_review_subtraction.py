"""Isolated synthetic regression checks; no real services or business records."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.database import Base
from app.business_review.c1 import VERSION
from app.business_review.c1_rule_review import review_rules
from app.business_review.service import (archive_review_task, initial_review_incomplete,
    input_fingerprint, persist_working_values, run_response)
from app.business_review.orchestration import run_and_persist
from app.rule_engine.base import RuleResult, Status


def finding(rid, status='pass', **extra):
    return dict(finding_id=rid, rule_id=rid, raw_status='pass', status=status,
        why='Synthetic calculation', requires_resolution=status != 'pass', **extra)


class ReviewResponseAndReuseTests(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(id=1, task_code='SYNTHETIC-ONLY', borrower='Fixture',
            drawdown_currency='USD', drawdown_amount=None, documents=[], status=models.TaskStatus.TO_RECHECK)

    def response(self, findings, **decision):
        run = SimpleNamespace(id=1, input_hash=input_fingerprint(self.task), status='needs_review',
            created_at=datetime.now(), findings=findings, decision_model=decision, advisories={})
        return run_response(run, self.task)

    def test_disposition_can_be_entered_while_approval_is_blocked(self):
        row = finding('A', hard_rule_difference=True, tier='c1_initial_review')
        result = self.response([row])
        self.assertIsNotNone(result['findings'][0]['completion_blocked_reason'])
        self.assertIsNone(result['findings'][0]['resolution_blocked_reason'])
        self.assertEqual(result['status'], 'needs_review')

    def test_real_hard_failure_still_blocks_disposition(self):
        result = self.response([finding('A', 'fail', tier='strong_rule')])
        self.assertIsNotNone(result['findings'][0]['resolution_blocked_reason'])

    def test_current_status_uses_actual_unresolved_items(self):
        row = finding('A')
        row.update(hard_rule_difference=True, requires_resolution=True, resolution={'actor_id': 3})
        self.assertEqual(self.response([row])['status'], 'ready_for_approval')

    def test_only_technical_errors_are_retryable_on_current_unarchived_input(self):
        self.assertFalse(self.response([finding('A', 'needs_review')], status='partial')['retryable'])
        row = finding('A', 'needs_review', c1_review={'service_error': 'sdk_failed'})
        self.assertTrue(self.response([row])['retryable'])
        self.assertTrue(self.response([], field_resolution={'errors': [{'code': 'sdk_failed'}]})['retryable'])
        self.task.status = models.TaskStatus.COMPLETED
        self.assertFalse(self.response([row])['retryable'])

    def test_technical_failure_cannot_be_archived_after_manual_disposition(self):
        for model, row in (
                ({'status': 'partial'}, finding('A', 'needs_review',
                    c1_review={'service_error': 'sdk_failed'}, resolution={'actor_id': 3})),
                ({'status': 'completed', 'field_resolution': {'errors': [{'code': 'sdk_failed'}]}},
                    finding('A', resolution={'actor_id': 3}))):
            with self.subTest(model=model):
                run = SimpleNamespace(id=1, input_hash=input_fingerprint(self.task), created_at=datetime.now(),
                    findings=[row], decision_model=model, advisories={})
                self.assertTrue(initial_review_incomplete(run))
                self.assertEqual(run_response(run, self.task)['status'], 'needs_review')
                with patch('app.business_review.service._lock_current_run', return_value=run):
                    with self.assertRaisesRegex(ValueError, '技术失败'):
                        archive_review_task(None, self.task, run, actor=SimpleNamespace(id=3), comment='')

    def test_cached_success_skips_ai_but_failed_rule_retries(self):
        rows = [finding('A'), finding('B', 'needs_review')]
        old = [finding('A', c1={'version': VERSION}, c1_review={'status': 'pass', 'reason': 'Prior evidence'}),
               finding('B', 'needs_review', c1={'version': VERSION},
                       c1_review={'status': 'needs_review', 'service_error': 'sdk_failed'})]
        def decide(state, questions, client, **kwargs):
            self.assertEqual([q.id for q in questions], ['B'])
            return {'items': {'B': {'status': 'not_applicable', 'reason': 'Synthetic scope'}}, 'version': VERSION}
        with patch('app.business_review.c1_rule_review.decide', side_effect=decide) as sdk:
            result = review_rules(self.task, rows, None, previous_findings=old)
        self.assertEqual(sdk.call_count, 1)
        self.assertEqual(result['reused_rule_ids'], ['A'])
        self.assertEqual(rows[0]['why'], 'Prior evidence')
        self.assertEqual(rows[1]['status'], 'not_applicable')

    def test_all_cached_rows_require_no_ai_call(self):
        old = [finding('A', c1={'version': VERSION}, c1_review={'status': 'fail', 'reason': 'Prior conflict'})]
        with patch('app.business_review.c1_rule_review.decide') as sdk:
            result = review_rules(self.task, [finding('A')], None, previous_findings=old)
        sdk.assert_not_called()
        self.assertEqual(result['batches'], [])
        self.assertEqual(result['items']['A']['status'], 'fail')

    def test_business_doubt_is_reused_when_an_independent_technical_failure_retries(self):
        prior_analysis = {'status': 'needs_review', 'reason': 'Synthetic source needs checking',
                          'trace': [{'analysis_issue': 'unsupported_evidence',
                                     'original_result': {'status': 'pass', 'reason': 'Original analysis'}}]}
        old = [finding('A', 'needs_review', c1={'version': VERSION}, c1_review=prior_analysis),
               finding('B', 'needs_review', c1={'version': VERSION},
                       c1_review={'status': 'needs_review', 'service_error': 'sdk_failed'})]
        with patch('app.business_review.c1_rule_review.decide',
                   return_value={'items': {'B': {'status': 'pass', 'reason': 'Recovered connection'}}}) as sdk:
            rows = [finding('A'), finding('B')]
            result = review_rules(self.task, rows, None, previous_findings=old)
        self.assertEqual([q.id for q in sdk.call_args.args[1]], ['B'])
        self.assertEqual(result['reused_rule_ids'], ['A'])
        self.assertEqual(result['items']['A'], prior_analysis)
        response = self.response(rows)
        self.assertFalse(response['retryable'])
        self.assertEqual(response['status'], 'needs_review')
        self.assertFalse(rows[0]['c1_review']['final_approval'])

    def test_missing_and_failed_batch_items_expose_technical_error(self):
        for kwargs in ({'return_value': {'items': {}}}, {'side_effect': RuntimeError('synthetic')}):
            with self.subTest(kwargs=kwargs), patch('app.business_review.c1_rule_review.decide', **kwargs):
                result = review_rules(self.task, [finding('A')], None)
                self.assertTrue(result['items']['A']['service_error'])
                self.assertEqual(result['items']['A']['status'], 'needs_review')


class SnapshotReviewTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.engine = create_engine('sqlite:///' + str(Path(self.folder.name) / 'isolated.db'))
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.db.close)
        self.task = models.ReviewTask(task_code='SYNTHETIC-SNAPSHOT', borrower='Fixture',
            drawdown_currency='USD', status=models.TaskStatus.TO_RECHECK)
        self.task.documents = [models.Document(doc_code='DD', type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
            fields={'purpose': 'old'}, field_sources={'purpose': {'page': 1, 'bbox': [.1, .1, .3, .3]}})]
        self.db.add(self.task)
        self.db.flush()
        persist_working_values(self.task)
        self.task_id, self.doc_id = self.task.id, self.task.documents[0].id
        self.old = models.BusinessReviewRun(task_id=self.task_id, input_hash=input_fingerprint(self.task),
            status='needs_review', findings=[], decision_model={'version': VERSION})
        self.db.add(self.old)
        self.db.add(models.CheckResult(task_id=self.task_id, rule_id='OLD', rule_name='Synthetic original',
            dimension='A', status='fail', why='Keep until a replacement is saved'))
        self.db.commit()
        self.result = RuleResult('A', 'Synthetic rule', 'A', Status.PASS)

    def evaluation(self, task, results, **kwargs):
        self.assertFalse(self.db.in_transaction(), 'AI must not hold an open SQL transaction')
        self.assertIsInstance(task, SimpleNamespace)
        self.assertIsInstance(task.documents[0], SimpleNamespace)
        with Session(self.engine) as other:
            self.assertEqual(other.get(models.Document, self.doc_id).fields['purpose'], 'new')
        return [finding('A')], {'status': 'completed', 'version': VERSION}

    def test_ai_runs_outside_transaction_and_result_replaces_old_only_after_success(self):
        self.task.documents[0].fields = {'purpose': 'new'}
        with patch('app.business_review.orchestration.run_all', return_value=[self.result]), \
             patch('app.business_review.orchestration.evaluate_review', side_effect=self.evaluation):
            run_and_persist(self.db, self.task, actor_id=None)
        self.db.commit()
        self.assertEqual([r.rule_id for r in self.db.query(models.CheckResult).all()], ['A'])
        latest = self.db.query(models.BusinessReviewRun).order_by(models.BusinessReviewRun.id.desc()).first()
        self.assertEqual(latest.input_hash, input_fingerprint(self.task))

    def test_execution_failure_keeps_saved_input_and_prior_result(self):
        self.task.documents[0].fields = {'purpose': 'new'}
        def fail(*args, **kwargs):
            self.evaluation(*args, **kwargs)
            raise RuntimeError('Synthetic unavailable model')
        with patch('app.business_review.orchestration.run_all', return_value=[self.result]), \
             patch('app.business_review.orchestration.evaluate_review', side_effect=fail):
            with self.assertRaises(HTTPException) as error:
                run_and_persist(self.db, self.task)
        self.assertEqual(error.exception.status_code, 502)
        self.assertTrue(error.exception.detail['inputs_saved'])
        self.db.rollback()
        self.assertEqual(self.db.get(models.Document, self.doc_id).fields['purpose'], 'new')
        self.assertEqual([r.rule_id for r in self.db.query(models.CheckResult).all()], ['OLD'])
        self.assertEqual(self.db.query(models.BusinessReviewRun).count(), 1)

    def test_concurrent_material_change_cannot_be_overwritten(self):
        self.task.documents[0].fields = {'purpose': 'new'}
        def concurrent(*args, **kwargs):
            computed = self.evaluation(*args, **kwargs)
            with Session(self.engine) as other:
                other.get(models.Document, self.doc_id).fields = {'purpose': 'latest'}
                other.commit()
            return computed
        with patch('app.business_review.orchestration.run_all', return_value=[self.result]), \
             patch('app.business_review.orchestration.evaluate_review', side_effect=concurrent):
            with self.assertRaises(HTTPException) as error:
                run_and_persist(self.db, self.task)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.db.get(models.Document, self.doc_id).fields['purpose'], 'latest')
        self.assertEqual(self.db.query(models.BusinessReviewRun).count(), 1)

    def test_same_input_reuses_result_and_retains_disposition_with_source_run(self):
        self.result.status = Status.FAIL
        row = finding('A', hard_rule_difference=True, c1={'version': VERSION},
            c1_review={'status': 'pass', 'reason': 'Synthetic scope correction'})
        row.update(raw_status='fail', requires_resolution=True, resolution={'actor_id': 3, 'action': 'acknowledge'})
        from app.business_review.incremental import basis, batch_rule_dependencies, code_version
        from app.business_review.service import _finding
        source = _finding(self.result)
        dependencies = batch_rule_dependencies([source], None)
        row['reuse_basis'] = basis(self.task, source, code_version(), {},
                                  batch_dependencies=dependencies.get(source['finding_id']))
        row['initial_review_basis'] = {'task_version': input_fingerprint(self.task)}
        self.old.findings = [row]
        self.old.advisories = {'A': {'status': 'pending'}}
        self.db.commit()
        fake_client = SimpleNamespace(calls=[], close=lambda: None)
        with patch('app.business_review.orchestration.run_all', return_value=[self.result]), \
             patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client', return_value=fake_client), \
             patch('app.business_review.c1_rule_review.decide') as sdk:
            run_and_persist(self.db, self.task)
        self.db.commit()
        sdk.assert_not_called()
        latest = self.db.query(models.BusinessReviewRun).order_by(models.BusinessReviewRun.id.desc()).first()
        self.assertEqual(latest.findings[0]['resolution'], row['resolution'])
        self.assertEqual(latest.findings[0]['reused_from_run_id'], self.old.id)
        self.assertEqual(latest.status, 'ready_for_approval')
        self.assertEqual(latest.advisories, self.old.advisories)

    def test_changed_input_does_not_reuse_prior_ai_or_disposition(self):
        self.old.findings = [finding('A', c1={'version': VERSION}, c1_review={'status': 'pass'},
            resolution={'actor_id': 3})]
        self.db.commit()
        self.task.documents[0].fields = {'purpose': 'new'}
        fake_client = SimpleNamespace(calls=[], close=lambda: None)
        with patch('app.business_review.orchestration.run_all', return_value=[self.result]), \
             patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client', return_value=fake_client), \
             patch('app.business_review.c1_rule_review.decide', return_value={
                 'items': {'A': {'status': 'needs_review', 'reason': 'New synthetic input'}}}) as sdk:
            run_and_persist(self.db, self.task)
        self.db.commit()
        self.assertEqual(sdk.call_count, 1)
        latest = self.db.query(models.BusinessReviewRun).order_by(models.BusinessReviewRun.id.desc()).first()
        self.assertIsNone(latest.findings[0].get('resolution'))
        self.assertNotIn('reused_from_run_id', latest.findings[0])


class SavedInputApiTests(unittest.TestCase):
    from .test_field_verifications import FieldVerificationTests as _fixtures
    make_task = _fixtures.make_task
    tearDown = _fixtures.tearDown

    def setUp(self):
        mocked = patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', False)
        mocked.start()
        self.addCleanup(mocked.stop)
        self._fixtures.setUp(self)

    def test_field_save_returns_explicit_error_without_losing_input_or_audit(self):
        code, doc_id = self.make_task()
        with patch('app.business_review.orchestration.evaluate_review', side_effect=RuntimeError('Synthetic execution failure')):
            response = self.client.patch(f'/api/tasks/{code}/documents/{doc_id}/fields', headers=self.operator,
                json={'updates': [{'field_key': 'purpose', 'value': 'Synthetic replacement'}]})
        self.assertEqual(response.status_code, 502, response.text)
        self.assertTrue(response.json()['detail']['inputs_saved'])
        with self.sessions() as db:
            saved = db.get(models.Document, doc_id)
            self.assertEqual(saved.fields['purpose'], 'Synthetic replacement')
            self.assertEqual(saved.fields['_field_edits'][-1]['field_key'], 'purpose')

    def test_failed_supplement_review_retains_batch_old_material_and_audit(self):
        code, doc_id = self.make_task()
        with self.sessions() as db:
            db.get(models.Document, doc_id).task.status = models.TaskStatus.NEED_SUPPLEMENT
            db.commit()
        result = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator).json()
        with patch('app.business_review.orchestration.evaluate_review', side_effect=RuntimeError('Synthetic execution failure')):
            response = self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator, json={
                'note': '', 'input_digest': result['current_supplement_digest'],
                'field_updates': [{'doc_code': 'DD-1', 'field_key': 'purpose', 'value': 'Synthetic supplement'}]})
        self.assertEqual(response.status_code, 502, response.text)
        with self.sessions() as db:
            self.assertEqual(db.get(models.Document, doc_id).fields['purpose'], 'Synthetic supplement')
            self.assertEqual(db.query(models.Supplement).count(), 1)
            audit = db.query(models.BusinessReviewEvent).filter_by(action='supplement').one()
            self.assertTrue(audit.detail['review_pending'])
            self.assertEqual(audit.detail['previous_documents'][0]['fields']['purpose'], '采购货物')


if __name__ == '__main__':
    unittest.main()
