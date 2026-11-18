"""Offline current-rule binding; never call a model or archive business data."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import models, workbench_mail_service as mail
from app.business_review.service import archive_review_task, unresolved_findings
from tests import test_workbench_mail as fixtures


class CurrentRuleMailTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WorkbenchMailTests(methodName='runTest')
        self.fixture.setUp()
        self.rule = dict(rule_id='gap', version=1, content_hash='on', enabled=True)
        self.catalog = patch('app.rule_management.service.list_rules', side_effect=lambda db: [deepcopy(self.rule)])
        self.catalog.start()
        rows = deepcopy(self.fixture.run.findings)
        rows[0]['rule_revision'] = deepcopy(self.rule)
        self.fixture.run.findings = rows
        self.fixture.db.commit()

    def tearDown(self):
        self.catalog.stop()
        self.fixture.tearDown()

    def test_pending_change_invalidates_mail_without_rewriting_or_calling_model(self):
        f = self.fixture
        original = f.save()
        f.review(original)
        self.rule.update(version=2, content_hash='off', enabled=False)
        with patch('app.workbench_mail_service.update_mail') as sdk:
            response = mail.mail_response(f.db, f.task, f.maker)
            self.assertEqual(response['sync_status'], 'not_synced')
            self.assertFalse(response['reviewed'])
            self.assertTrue(response['current_review']['rules_pending'])
            self.assertIn('重审受影响项', response['sync_error'])
            self.assertEqual(response['current']['body'], original.body)
            self.assertEqual(response['current_review'], mail.current_binding(f.db, f.task)[1])
            payload = dict(expected_version_id=original.id, expected_review_run_id=f.run.id,
                           expected_task_input_hash=mail.input_fingerprint(f.task))
            synced = f.client.post(f'/api/tasks/{f.task.task_code}/mail/sync', json=payload)
            self.assertEqual(synced.status_code, 200, synced.text)
            self.assertEqual(synced.json()['sync_status'], 'failed')
            sdk.assert_not_called()
        self.assertEqual(f.run.findings[0]['rule_revision']['version'], 1)

    def test_applied_disable_removes_old_mail_fact_and_reenable_is_pending(self):
        f = self.fixture
        original = f.save()
        base = mail.prepare_mail_snapshot(f.db, f.task)
        self.rule.update(version=2, content_hash='off', enabled=False)
        rows = deepcopy(f.run.findings)
        rows[0]['rule_revision'] = deepcopy(self.rule)
        f.run = f.new_run(rows)
        effective = mail.current_configuration_findings(f.db, rows)
        with patch('app.workbench_mail_service.update_mail', return_value={
                'status': 'ready', 'content': {**base, 'body': 'Original greeting and signature'},
                'patch': [], 'changes_summary': 'Remove disabled check only'}) as sdk:
            plan = mail.plan_mail_update(base, effective)
        self.assertEqual(sdk.call_args.args[1], [])
        self.assertEqual(sdk.call_args.args[2]['removed'][0]['finding_id'], 'gap')
        saved = mail.apply_planned_update(f.db, f.task, f.run, plan)
        f.db.commit()
        self.assertIsNotNone(saved)
        self.assertEqual(saved.source_findings, [])
        self.assertEqual(original.body, '称呼\n\n待核发票\n\n落款')
        self.assertEqual(mail.mail_response(f.db, f.task, f.maker)['sync_status'], 'synced')
        self.rule.update(version=3, content_hash='on-again', enabled=True)
        response = mail.mail_response(f.db, f.task, f.maker)
        self.assertTrue(response['current_review']['rules_pending'])
        self.assertEqual(response['sync_status'], 'not_synced')

    def test_configuration_change_during_patch_is_rejected_without_overwriting(self):
        f = self.fixture
        original = f.save()
        plan = mail.plan_mail_update(mail.prepare_mail_snapshot(f.db, f.task),
                                     mail.current_configuration_findings(f.db, f.run.findings))
        self.rule.update(version=2, content_hash='off', enabled=False)
        self.assertIsNone(mail.apply_planned_update(f.db, f.task, f.run, plan))
        self.assertEqual(mail.state_and_version(f.db, f.task.id)[1].id, original.id)

    def test_archived_mail_keeps_its_recorded_basis_when_global_rules_change(self):
        f = self.fixture
        original = f.save()
        f.review(original)
        f.task.status = models.TaskStatus.COMPLETED
        f.db.commit()
        self.rule.update(version=2, content_hash='off', enabled=False)
        response = mail.mail_response(f.db, f.task, f.maker)
        self.assertEqual(response['sync_status'], 'synced')
        self.assertTrue(response['reviewed'])
        self.assertFalse(response['can_edit'])
        self.assertEqual(response['current_review'], mail.current_binding(f.db, f.task)[1])


class DisabledRuleArchiveTests(unittest.TestCase):
    def test_pending_config_requires_explicit_application_then_disabled_old_risk_does_not_block(self):
        from app.business_review.rule_settings import annotate_current_rule_configuration
        rule = dict(version=2, content_hash='off', enabled=False)
        finding = dict(finding_id='RULE:PAY', rule_id='RULE', status='fail', requires_resolution=True,
                       tier='strong_rule', rule_revision=dict(version=1, content_hash='on', enabled=True))
        run = SimpleNamespace(id=3, findings=[finding], decision_model={}, input_hash='input')
        task = SimpleNamespace(id=2, status=models.TaskStatus.TO_RECHECK)
        db = Mock()
        def effective(*_):
            return annotate_current_rule_configuration(run.findings, {'rules': {'RULE': rule}})
        with patch('app.business_review.service._lock_current_run', return_value=run), \
             patch('app.business_review.rule_settings.current_configuration_findings', side_effect=effective), \
             patch('app.workbench_mail_service.assert_mail_reviewed', return_value=SimpleNamespace(version_id=4, id=5)) as reviewed:
            with self.assertRaisesRegex(ValueError, '重审受影响项'):
                archive_review_task(db, task, run, actor=SimpleNamespace(id=1), comment='')
            reviewed.assert_not_called()
            finding['rule_revision'] = deepcopy(rule)
            archive_review_task(db, task, run, actor=SimpleNamespace(id=1), comment='')
            self.assertEqual(task.status, models.TaskStatus.COMPLETED)
            self.assertEqual(finding['status'], 'fail')  # Stored history is intact.
        self.assertEqual(unresolved_findings(SimpleNamespace(findings=[finding])), [])
        self.assertEqual(len(unresolved_findings(SimpleNamespace(findings=[
            dict(finding, rule_revision={'enabled': True})]))), 1)


if __name__ == '__main__':
    unittest.main()
