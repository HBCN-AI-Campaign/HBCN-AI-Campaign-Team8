"""Offline completion and audited disposition regressions."""
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.database import Base
from app.business_review.completion_gate import blocking_reason, completion_blockers
from app.business_review.service import input_fingerprint, record_resolution, unresolved_findings


class CompletionGateTests(unittest.TestCase):
    def test_old_resolution_does_not_clear_hard_failure(self):
        finding = {"tier": "strong_rule", "status": "fail", "resolution": {"action": "approve_exception"}}
        self.assertIsNotNone(blocking_reason(finding))
        self.assertEqual(completion_blockers([finding]), [finding])

    def test_unresolved_raw_failure_blocks_even_when_c1_downgrades_to_review(self):
        finding = {"tier": "c1_initial_review", "status": "needs_review", "raw_status": "fail",
                   "hard_rule_difference": True, "resolution": None}
        self.assertIn("原确定性失败", blocking_reason(finding))

    def test_missing_evidence_and_unverified_input_cannot_be_acknowledged(self):
        for finding in [
            {"automation_blocked": True},
            {"tier": "parse_quality", "status": "needs_review"},
            {"rule_id": "PARSING_READY", "status": "needs_review"},
            {"rule_id": "FACILITY_APPLICABILITY", "status": "needs_review"},
            {"status": "needs_review", "why": "缺少必需支付指令"},
        ]:
            with self.subTest(finding=finding):
                finding["resolution"] = {"action": "acknowledge"}
                self.assertIsNotNone(blocking_reason(finding))

    def test_semantic_review_and_confirmed_business_conflict_keep_human_route(self):
        self.assertIsNone(blocking_reason({"tier": "semantic_c1", "status": "needs_review"}))
        self.assertIsNone(blocking_reason({"status": "needs_review", "business_conflict": "policy"}))

    def test_new_verified_pass_can_complete(self):
        self.assertFalse(completion_blockers([{"tier": "strong_rule", "status": "pass"}]))

    def test_current_structured_cause_is_independent_of_explanation_wording(self):
        for why in ("缺少必需支付指令", "Payment evidence is incomplete", ""):
            with self.subTest(why=why):
                current = {"status": "needs_review", "why": why,
                           "completion_cause": "required_evidence_missing"}
                self.assertIsNotNone(blocking_reason(current))
                current["completion_cause"] = None
                self.assertIsNone(blocking_reason(current))

    def test_legacy_conversion_preserves_exact_previous_scope_and_original_reason(self):
        for why in ("未核验不得当作通过", "缺少必需支付指令", "金额字段或必需文件不完整"):
            for state in ("needs_review", "pass", "fail", "not_applicable"):
                for conflict in (None, "policy"):
                    for automation in (None, False):
                        with self.subTest(why=why, state=state, conflict=conflict, automation=automation):
                            legacy = {"status": state, "why": why, "business_conflict": conflict}
                            if automation is not None:
                                legacy["automation_blocked"] = automation
                            original = dict(legacy)
                            self.assertEqual(bool(blocking_reason(legacy)),
                                             state == "needs_review" and not conflict)
                            self.assertEqual(legacy, original)

    def test_ambiguous_legacy_explanation_stays_unresolved_without_new_approval_gate(self):
        from types import SimpleNamespace
        legacy = {"status": "needs_review", "why": "需要核实，原因尚不明确",
                  "requires_resolution": True, "resolution": None}
        self.assertIsNone(blocking_reason(legacy))
        self.assertEqual(unresolved_findings(SimpleNamespace(findings=[legacy])), [legacy])

    def test_missing_amount_evidence_emits_a_structured_cause_before_ai(self):
        from app.business_review.service import _finding
        from app.rule_engine.base import DocBundle
        from app.rule_engine.rules import R_SupportingAmountChain
        result = R_SupportingAmountChain().evaluate(DocBundle({
            "COMMERCIAL_CONTRACT": [{"amount": "100"}],
            "PROFORMA_INVOICE": [{"amount": "50"}],
        }))
        result.why = "Display wording can change"
        current = _finding(result)
        self.assertEqual(current["completion_cause"], "required_evidence_missing")
        self.assertIsNotNone(blocking_reason(current))


class ResolutionRegressionTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.actor = models.User(username='resolution-regression', display_name='合成测试审核人',
            hashed_password='unused', role=models.Role.REVIEWER)
        self.task = models.ReviewTask(task_code='RESOLUTION-REGRESSION', borrower='Synthetic Borrower',
            drawdown_currency='USD', drawdown_amount=100, status=models.TaskStatus.TO_RECHECK)
        self.db.add_all([self.actor, self.task])
        self.db.flush()

    def make_run(self, **changes):
        finding = dict(finding_id='F', rule_id='F', tier='c1_initial_review', status='pass',
            raw_status='fail', why='Input scope corrected', hard_rule_difference=True,
            requires_resolution=True, resolution=None)
        finding.update(changes)
        run = models.BusinessReviewRun(task_id=self.task.id, input_hash=input_fingerprint(self.task),
            status='needs_review', findings=[finding])
        self.db.add(run)
        self.db.flush()
        return run

    def resolve(self, run):
        return record_resolution(self.db, self.task, run, finding_id='F', action='acknowledge',
                                 reason='', actor=self.actor)

    def test_difference_disposition_is_audited_even_for_old_pass_without_resolution_flag(self):
        run = self.make_run(requires_resolution=False)
        self.assertTrue(unresolved_findings(run))
        self.resolve(run)
        self.db.commit()
        self.db.expire_all()
        self.assertEqual(run.status, 'ready_for_approval')
        self.assertEqual(unresolved_findings(run), [])
        self.assertTrue(run.findings[0]['hard_rule_difference'])
        self.assertEqual(run.findings[0]['raw_status'], 'fail')
        self.assertEqual(run.findings[0]['resolution']['actor_id'], self.actor.id)
        self.assertFalse(run.findings[0]['resolution']['reason_provided'])
        event = self.db.query(models.BusinessReviewEvent).filter_by(run_id=run.id).one()
        self.assertEqual((event.action, event.reason, event.actor_id), ('acknowledge', '', self.actor.id))
        self.assertEqual(event.detail['input_hash'], run.input_hash)
        previous_resolution = dict(run.findings[0]['resolution'])
        record_resolution(self.db, self.task, run, finding_id='F', action='acknowledge',
                          reason='更正处置依据', actor=self.actor)
        self.db.commit()
        self.db.expire_all()
        events = self.db.query(models.BusinessReviewEvent).filter_by(run_id=run.id).order_by(
            models.BusinessReviewEvent.id).all()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].detail['operation'], 'record_resolution')
        self.assertEqual(events[1].detail['operation'], 'correct_resolution')
        self.assertEqual(events[1].detail['previous_resolution'], previous_resolution)
        self.assertEqual(events[1].detail['resolution'], run.findings[0]['resolution'])
        self.assertEqual(run.findings[0]['resolution']['reason'], '更正处置依据')
        self.assertEqual(unresolved_findings(run), [])

    def test_difference_cannot_clear_independent_hard_blockers_or_write_partial_audit(self):
        for changes in ({'automation_blocked': True},
                        {'tier': 'parse_quality', 'status': 'needs_review'},
                        {'rule_id': 'PARSING_READY', 'status': 'needs_review'},
                        {'rule_id': 'FACILITY_APPLICABILITY', 'status': 'needs_review'},
                        {'status': 'needs_review', 'why': '缺少必需支付指令'}):
            with self.subTest(changes=changes):
                run = self.make_run(**changes)
                with self.assertRaisesRegex(ValueError, '不能通过登记处置'):
                    self.resolve(run)
                self.db.flush()
                self.assertIsNone(run.findings[0]['resolution'])
                self.assertTrue(unresolved_findings(run))
                self.assertEqual(self.db.query(models.BusinessReviewEvent).filter_by(run_id=run.id).count(), 0)

    def test_changed_input_still_rejects_disposition(self):
        run = self.make_run()
        self.task.borrower = 'Changed input'
        self.db.flush()
        with self.assertRaisesRegex(ValueError, '材料已变化'):
            self.resolve(run)
        self.assertIsNone(run.findings[0]['resolution'])
