"""Isolated archive read/lock regressions; no queue workers or external calls."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import update

from app import models
from app.routers import tasks
from app.schemas import SubmitReviewIn
from tests import test_workbench_mail as fixtures


class ArchivedReviewConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WorkbenchMailTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def read_review(self, *, archived, revision, public_enabled, old_overlay=None, include_audit=False):
        f = self.fixture
        finding = dict(finding_id='R01S01', rule_id='R01S01', rule_name='Recorded risk',
            status='fail', risk_level='high', reason='Recorded conflict', requires_resolution=True)
        if revision is not None:
            finding['rule_revision'] = deepcopy(revision)
        if old_overlay is not None:
            finding['current_rule_configuration'] = deepcopy(old_overlay)
        f.run.findings = [finding]
        f.task.status = models.TaskStatus.COMPLETED if archived else models.TaskStatus.TO_RECHECK
        f.db.commit()
        before = deepcopy(f.run.findings)
        snapshot = {'rules': {'R01S01': dict(version=99, content_hash='today', enabled=public_enabled)}}
        with patch('app.rule_management.service.capture_snapshot', return_value=snapshot) as capture, \
             patch('app.business_review.execution.latest_execution', return_value=None):
            result = tasks.get_business_review(f.task.task_code, db=f.db, user=f.maker,
                                               include_audit=include_audit)
        self.assertEqual(f.run.findings, before)
        f.db.refresh(f.run)
        self.assertEqual(f.run.findings, before)
        return result, capture

    def test_archived_enabled_risk_survives_public_disable_in_compact_and_audit_reads(self):
        for audit in (False, True):
            with self.subTest(include_audit=audit):
                result, capture = self.read_review(archived=True, include_audit=audit,
                    revision=dict(version=1, content_hash='frozen', enabled=True), public_enabled=False)
                capture.assert_not_called()
                self.assertEqual(result['updated_rule_ids'], [])
                finding = result['findings'][0]
                self.assertTrue(finding['current_rule_configuration']['enabled'])
                self.assertFalse(finding['current_rule_configuration']['pending_review'])
                self.assertEqual(finding['rule_revision']['version'], 1)
                section = result['review_summary']['sections'][0]
                self.assertEqual(section['disabled_count'], 0)
                self.assertEqual(section['items'][0]['risk_level'], 'high')

    def test_archived_disabled_revision_stays_disabled_after_public_enable(self):
        result, capture = self.read_review(archived=True,
            revision=dict(version=2, content_hash='disabled-at-archive', enabled=False), public_enabled=True)
        capture.assert_not_called()
        config = result['findings'][0]['current_rule_configuration']
        self.assertFalse(config['enabled'])
        self.assertTrue(config['applied'])
        self.assertFalse(config['pending_review'])
        self.assertNotIn('待应用', config['notice'])
        section = result['review_summary']['sections'][0]
        self.assertEqual(section['disabled_count'], 1)
        self.assertEqual(section['items'], [])

    def test_archived_legacy_does_not_invent_revision_or_keep_stale_overlay(self):
        result, capture = self.read_review(archived=True, revision=None, public_enabled=False,
            old_overlay=dict(enabled=False, version=99, pending_review=True, notice='旧版本结果待应用'))
        capture.assert_not_called()
        finding = result['findings'][0]
        self.assertNotIn('rule_revision', finding)
        self.assertNotIn('current_rule_configuration', finding)
        self.assertEqual(finding['rule_version_status'], 'not_recorded')
        self.assertEqual(result['updated_rule_ids'], [])
        self.assertEqual(result['review_summary']['sections'][0]['items'][0]['risk_level'], 'high')

    def test_archived_partial_metadata_does_not_invent_version(self):
        result, _ = self.read_review(archived=True, revision={'enabled': False}, public_enabled=True)
        config = result['findings'][0]['current_rule_configuration']
        self.assertFalse(config['enabled'])
        self.assertNotIn('version', config)
        self.assertNotIn('content_hash', config)

    def test_unarchived_still_uses_public_configuration_and_marks_pending(self):
        result, capture = self.read_review(archived=False,
            revision=dict(version=1, content_hash='frozen', enabled=True), public_enabled=False)
        capture.assert_called_once()
        self.assertEqual(result['updated_rule_ids'], ['R01S01'])
        config = result['findings'][0]['current_rule_configuration']
        self.assertFalse(config['enabled'])
        self.assertTrue(config['pending_review'])
        self.assertEqual(config['version'], 99)

    def test_submit_rejects_archive_committed_after_initial_read_before_lock(self):
        f = self.fixture
        real_lock = tasks.lock_task_inputs

        def archive_then_lock(db, task):
            # Deterministically arrange the competing commit before lock refresh;
            # SQLite does not emulate PostgreSQL's concurrent FOR UPDATE wait.
            with f.sessions() as other:
                other.execute(update(models.ReviewTask).where(models.ReviewTask.id == task.id)
                              .values(status=models.TaskStatus.COMPLETED))
                other.commit()
            self.assertEqual(task.status, models.TaskStatus.TO_RECHECK)
            return real_lock(db, task)

        with patch.object(tasks, 'lock_task_inputs', side_effect=archive_then_lock), \
             patch.object(tasks, '_task_out', return_value={}) as output:
            with self.assertRaises(HTTPException) as caught:
                tasks.submit_for_review(f.task.task_code, SubmitReviewIn(reviewer_id=f.checker.id),
                                        db=f.db, user=f.maker)
        self.assertEqual(caught.exception.status_code, 409)
        output.assert_not_called()
        f.db.refresh(f.task)
        self.assertEqual(f.task.status, models.TaskStatus.COMPLETED)
        self.assertIsNone(f.task.assigned_reviewer_id)

    def test_normal_submit_still_assigns_reviewer(self):
        f = self.fixture
        with patch.object(tasks, '_task_out', side_effect=lambda task: task):
            task = tasks.submit_for_review(f.task.task_code,
                SubmitReviewIn(reviewer_id=f.checker.id, comment='Recorded handoff'), db=f.db, user=f.maker)
        self.assertEqual(task.status, models.TaskStatus.TO_RECHECK)
        self.assertEqual(task.assigned_reviewer_id, f.checker.id)
        self.assertEqual(task.supplement_note, 'Recorded handoff')


if __name__ == '__main__':
    unittest.main()
