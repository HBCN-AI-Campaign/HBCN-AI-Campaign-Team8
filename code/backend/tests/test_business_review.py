"""Business review snapshot, audit, and completion gate regressions."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import URL, create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.business_review.service import (
    create_review_run,
    input_fingerprint,
    record_advisory,
    record_resolution,
)
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.rule_engine.base import RuleResult, Status
from app.schemas import ParsedField
from app.security import create_access_token


class BusinessReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add_all([
                models.User(username="br-operator", display_name="经办人", hashed_password="unused", role=models.Role.OPERATOR),
                models.User(username="br-reviewer", display_name="审核人", hashed_password="unused", role=models.Role.REVIEWER),
                models.Customer(customer_no="BR0001", name="审核测试企业"),
            ])
            db.commit()

        def isolated_db():
            with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = isolated_db
        self.engine_patch = patch("app.main.engine", self.engine)
        self.engine_patch.start()
        self.client = TestClient(app)
        self.client.__enter__()
        self.operator = {"Authorization": "Bearer " + create_access_token("br-operator", "operator")}
        self.reviewer = {"Authorization": "Bearer " + create_access_token("br-reviewer", "reviewer")}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.engine_patch.stop()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def create_task(self):
        response = self.client.post("/api/tasks", headers=self.operator, json={
            "customer_no": "BR0001", "borrower": "审核测试企业",
            "drawdown_currency": "USD", "drawdown_amount": 100,
            "documents": [{"doc_code": "FOL-1", "type_code": "FACILITY_LETTER",
                           "fields": {"borrower": "审核测试企业", "currency": "USD", "facility_amount": 1000}}],
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_code"]

    def test_business_review_requires_reviewer_resolution_before_archive(self):
        code = self.create_task()
        # Exercise an allowed human judgement, separate from evidence blockers.
        # The hard/missing-evidence rejection paths are tested below.
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            task.documents[0].fields = {}
            create_review_run(db, task, results=[RuleResult(
                rule_id="SYNTHETIC_HUMAN_JUDGEMENT", rule_name="合成语义待复核项",
                dimension="语义", status=Status.WARN, why="语义需人工判断", suggestion="核实后登记",
            )])
            db.commit()
        fetched = self.client.get(f"/api/tasks/{code}/business-review", headers=self.operator)
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["decision_model"]["status"], "not_configured")
        self.assertEqual(self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.operator).status_code, 403)

        self.assertEqual(self.client.post(f"/api/tasks/{code}/ai/complete", headers=self.reviewer).status_code, 200)
        blocked = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": ""})
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("未处置", blocked.json()["detail"])

        review = fetched.json()
        unresolved = [item for item in review["findings"] if item["requires_resolution"]]
        self.assertTrue(unresolved)
        # 理由可空（用户 2026-10-25 裁决）：空理由不再被拒，但必须留痕并标出未填理由
        first = unresolved[0]
        first_action = "approve_exception" if first["status"] == "fail" else "acknowledge"
        blank_reason = self.client.post(f"/api/tasks/{code}/business-review/resolve", headers=self.reviewer, json={
            "finding_id": first["finding_id"], "action": first_action, "reason": "   ",
        })
        self.assertEqual(blank_reason.status_code, 200, blank_reason.text)
        blank_finding = next(item for item in blank_reason.json()["findings"]
                             if item["finding_id"] == first["finding_id"])
        self.assertEqual(blank_finding["resolution"]["reason"], "", "未填理由不得被编造")
        self.assertFalse(blank_finding["resolution"]["reason_provided"], "未填理由要能被筛出来")
        self.assertTrue(blank_finding["resolution"]["actor_name"], "谁处置的必须留痕")

        for finding in unresolved[1:]:
            action = "approve_exception" if finding["status"] == "fail" else "acknowledge"
            resolved = self.client.post(f"/api/tasks/{code}/business-review/resolve", headers=self.reviewer, json={
                "finding_id": finding["finding_id"], "action": action, "reason": "集成测试：记录审核处置理由",
            })
            self.assertEqual(resolved.status_code, 200, resolved.text)
            updated = next(item for item in resolved.json()["findings"] if item["finding_id"] == finding["finding_id"])
            self.assertIsNotNone(updated["resolution"])

        final_review = self.client.get(f"/api/tasks/{code}/business-review", headers=self.reviewer)
        self.assertEqual(final_review.status_code, 200)
        self.assertEqual(final_review.json()["status"], "ready_for_approval", final_review.json())
        completed = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": "集成测试"})
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["status"], "completed")

        finding_id = unresolved[0]["finding_id"]
        with patch("app.routers.tasks.run_all") as run_all:
            rerun = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
            self.assertEqual(rerun.status_code, 409)
            run_all.assert_not_called()
        action = "approve_exception" if unresolved[0]["status"] == "fail" else "acknowledge"
        resolve_after_archive = self.client.post(f"/api/tasks/{code}/business-review/resolve", headers=self.reviewer, json={
            "finding_id": finding_id, "action": action, "reason": "归档后不应接受新处置",
        })
        self.assertEqual(resolve_after_archive.status_code, 409)
        with patch("app.assistant_service.run_agent_events", side_effect=AssertionError("不应调用 AI 服务")):
            advice_after_archive = self.client.post(f"/api/tasks/{code}/business-review/advice", headers=self.reviewer, json={
                "finding_id": finding_id, "question": "归档后能否追加参考？",
            })
        self.assertEqual(advice_after_archive.status_code, 409)
        returned = self.client.post(f"/api/tasks/{code}/return", headers=self.reviewer, json={"comment": "归档后不应退回"})
        self.assertEqual(returned.status_code, 409)
        ai_resolution = self.client.post(f"/api/tasks/{code}/ai/resolve", headers=self.reviewer, json={
            "pending_id": "R04", "kind": "accept", "comment": "归档后不应处置",
        })
        self.assertEqual(ai_resolution.status_code, 409)
        detail = self.client.get(f"/api/tasks/{code}", headers=self.reviewer).json()
        doc_id = detail["documents"][0]["id"]
        field_update = self.client.patch(f"/api/tasks/{code}/documents/{doc_id}/fields", headers=self.reviewer, json={
            "updates": [{"field_key": "borrower", "value": "不应覆盖的借款人"}],
        })
        self.assertEqual(field_update.status_code, 409)

        with self.sessions() as db:
            events = db.query(models.BusinessReviewEvent).filter_by(task_id=1).all()
            self.assertTrue(any(event.action == "complete" for event in events))
            self.assertTrue(all(event.actor_id for event in events))

    def test_changed_input_invalidates_existing_snapshot(self):
        code = self.create_task()
        self.client.post(f"/api/tasks/{code}/ai/complete", headers=self.reviewer)
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            task.documents[0].fields = {**task.documents[0].fields, "borrower": "变更后的借款人"}
            db.commit()
        response = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": ""})
        self.assertEqual(response.status_code, 409)
        self.assertIn("\u6750\u6599\u5df2\u53d8\u5316", response.json()["detail"])

    def test_rerun_preserves_old_snapshot_and_persists_new_version(self):
        code = self.create_task()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            first_run = db.query(models.BusinessReviewRun).filter_by(task_id=task.id).first()
            first_id, first_hash = first_run.id, first_run.input_hash
            task.documents[0].fields = {**task.documents[0].fields, "borrower": "恢复测试后的借款人"}
            db.commit()

        rerun = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
        self.assertEqual(rerun.status_code, 200, rerun.text)
        self.assertNotEqual(rerun.json()["run_id"], first_id)
        self.assertNotEqual(rerun.json()["input_hash"], first_hash)

        # A fresh Session sees both durable snapshots and the newest version.
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            runs = db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(models.BusinessReviewRun.id).all()
            self.assertEqual([run.id for run in runs], [first_id, rerun.json()["run_id"]])
            self.assertEqual(runs[0].input_hash, first_hash)
            self.assertEqual(runs[1].input_hash, rerun.json()["input_hash"])

    def test_vision_ocr_fields_require_review_before_archive(self):
        parsed = ParsedField.model_validate({
            "key": "borrower", "label": "借款人", "value": "审核测试企业", "confidence": 0,
            "source": {"page": 2, "bbox": None, "method": "vision_ocr", "confidence": 0},
        })
        self.assertEqual(parsed.source.method, "vision_ocr")
        self.assertIsNone(parsed.source.bbox)

        code = self.create_task()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            task.documents[0].field_sources = {
                "borrower": {"page": 2, "bbox": None, "method": "vision_ocr", "confidence": 0},
            }
            db.commit()

        run_response = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
        self.assertEqual(run_response.status_code, 200, run_response.text)
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            reviewer = db.query(models.User).filter_by(username="br-reviewer").first()
            run = db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(models.BusinessReviewRun.id.desc()).first()
            self.assertEqual(run.created_by, reviewer.id)
        self.client.post(f"/api/tasks/{code}/ai/complete", headers=self.reviewer)
        review = self.client.get(f"/api/tasks/{code}/business-review", headers=self.reviewer).json()
        finding = next(item for item in review["findings"] if item["rule_id"] == "OCR_PARSE_QUALITY_REVIEW")
        self.assertTrue(finding["requires_resolution"])
        self.assertEqual(finding["status"], "needs_review")
        self.assertEqual(finding["evidence"][2][1], "2")

        blocked = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": ""})
        self.assertEqual(blocked.status_code, 409)
        self.assertIn(finding["finding_id"], blocked.json()["detail"])

    def test_missing_field_location_requires_review_even_at_point_82_confidence(self):
        incomplete_sources = [
            {"bbox": [0.1, 0.1, 0.2, 0.2], "confidence": 0.82},
            {"page": 1, "bbox": None, "confidence": 0.82},
        ]
        for source in incomplete_sources:
            with self.subTest(source=source):
                code = self.create_task()
                with self.sessions() as db:
                    task = db.query(models.ReviewTask).filter_by(task_code=code).first()
                    task.documents[0].field_sources = {"borrower": source}
                    db.commit()

                run = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
                self.assertEqual(run.status_code, 200, run.text)
                finding = next(
                    item for item in run.json()["findings"]
                    if item["finding_id"] == "OCR_QUALITY__FOL-1__borrower"
                )
                self.assertEqual(finding["status"], "needs_review")
                self.assertTrue(finding["requires_resolution"])
                self.assertIn("缺少可核验", finding["why"])

                self.assertEqual(self.client.post(f"/api/tasks/{code}/ai/complete", headers=self.reviewer).status_code, 200)
                for other in run.json()["findings"]:
                    if not other["requires_resolution"] or other["finding_id"] == finding["finding_id"]:
                        continue
                    action = "approve_exception" if other["status"] == "fail" else "acknowledge"
                    response = self.client.post(f"/api/tasks/{code}/business-review/resolve", headers=self.reviewer, json={
                        "finding_id": other["finding_id"], "action": action, "reason": "API 回归：只保留目标定位缺口未处置",
                    })
                    expected = 409 if other.get("completion_blocked_reason") else 200
                    self.assertEqual(response.status_code, expected, response.text)
                rejected = self.client.post(f"/api/tasks/{code}/business-review/resolve", headers=self.reviewer, json={
                    "finding_id": finding["finding_id"], "action": "acknowledge", "reason": "",
                })
                self.assertEqual(rejected.status_code, 409)
                blocked = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": ""})
                self.assertEqual(blocked.status_code, 409)
                self.assertIn(finding["finding_id"], blocked.json()["detail"])

    def test_missing_payment_document_blocks_amount_chain_at_api(self):
        """金额链规则本身的回归：缺支付指令时判 warn 并阻塞完成。

        用例意图是**金额链规则**，所以必须把单据构造成「已有解析回执」的已核实状态。
        否则 runner.run_all 会因为 create_task() 走 API 建单时注入的
        NO_SERVER_PARSING_RECEIPT 整体早退，规则一条都不跑，这条用例会退化成
        「顺手被门禁满足」——那样的规则回归覆盖是假的（见下一条用例专门锁门禁行为）。
        """
        code = self.create_task()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            for doc in task.documents:
                doc.fields = {k: v for k, v in (doc.fields or {}).items() if k != "_parsing"}
            task.documents.extend([
                models.Document(
                    doc_code="CT-1", type_code=models.DocumentType.COMMERCIAL_CONTRACT,
                    fields={"amount": 100}, field_sources={},
                ),
                models.Document(
                    doc_code="IV-1", type_code=models.DocumentType.PROFORMA_INVOICE,
                    fields={"amount": 90}, field_sources={},
                ),
            ])
            db.commit()

        run = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
        self.assertEqual(run.status_code, 200, run.text)
        finding = next(item for item in run.json()["findings"] if item["rule_id"] == "SUPPORTING__AMOUNT")
        self.assertEqual(finding["raw_status"], "warn")
        self.assertEqual(finding["status"], "needs_review")
        self.assertTrue(finding["requires_resolution"])
        self.assertIn("缺少必需支付指令", finding["why"])

        self.assertEqual(self.client.post(f"/api/tasks/{code}/ai/complete", headers=self.reviewer).status_code, 200)
        for other in run.json()["findings"]:
            if not other["requires_resolution"] or other["finding_id"] == finding["finding_id"]:
                continue
            action = "approve_exception" if other["status"] == "fail" else "acknowledge"
            response = self.client.post(f"/api/tasks/{code}/business-review/resolve", headers=self.reviewer, json={
                "finding_id": other["finding_id"], "action": action, "reason": "API 回归：只保留支付指令缺件未处置",
            })
            expected = 409 if other.get("completion_blocked_reason") else 200
            self.assertEqual(response.status_code, expected, response.text)
        rejected = self.client.post(f"/api/tasks/{code}/business-review/resolve", headers=self.reviewer, json={
            "finding_id": finding["finding_id"], "action": "acknowledge", "reason": "",
        })
        self.assertEqual(rejected.status_code, 409)
        blocked = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": ""})
        self.assertEqual(blocked.status_code, 409)
        self.assertIn(finding["finding_id"], blocked.json()["detail"])

    def test_unverified_documents_run_all_rules_and_flag_dependent_ones_as_unverified(self):
        """未核实单据存在时：业务规则**照跑**；取自未核实数据的规则判为未核验(warn)。

        2026-10-25 门禁调整（架构师会话裁定 A）：原先 runner.run_all 在任一单据带未决标记时
        整体早退、只给 PARSING_READY，导致业务规则一条都不跑。现在 PARSING_READY 降级为
        结果列表里的一条 WARN，其余规则照跑；**取自未核实单据/字段的规则降为 WARN**，
        不得 PASS、不得 FAIL（依据 `AGENTS.md:25`、`AGENTS.md:40`）。
        整批单据都无解析回执时才维持整体停摆（见 tests.test_rule_runner_gate）。
        """
        code = self.create_task()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            # 给 FOL 一个分行、并补一份提款指令：让「提款分行==FOL指定分行」这条规则
            # 真的读到 FOL 的未核实字段（原判会是 PASS，必须被降级）
            fol = next(doc for doc in task.documents if doc.doc_code == "FOL-1")
            fol.fields = {**(fol.fields or {}), "lender_branch": "上海分行"}
            task.documents.append(
                models.Document(
                    doc_code="DD-1", type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
                    fields={"branch": "上海分行"}, field_sources={},
                ),
            )
            task.documents.extend([
                models.Document(
                    doc_code="CT-1", type_code=models.DocumentType.COMMERCIAL_CONTRACT,
                    fields={"amount": 100}, field_sources={},
                ),
                models.Document(
                    doc_code="IV-1", type_code=models.DocumentType.PROFORMA_INVOICE,
                    fields={"amount": 90}, field_sources={},
                ),
            ])
            db.commit()

        run = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
        self.assertEqual(run.status_code, 200, run.text)
        findings = run.json()["findings"]
        by_rule = {item["rule_id"]: item for item in findings}

        # 1) PARSING_READY 仍出现，且作为一条 WARN；未决单据清单必须写全
        ready = by_rule["PARSING_READY"]
        self.assertEqual(ready["raw_status"], "warn")
        self.assertEqual(ready["status"], "needs_review")
        self.assertTrue(ready["requires_resolution"])
        self.assertIn("FOL-1", ready["why"], "未决单据清单必须写全")

        # 2) 业务规则确实跑了（不再只有 PARSING_READY 一条）
        strong_rules = [item for item in findings if item["tier"] == "strong_rule"]
        self.assertGreater(len(strong_rules), 1, "业务规则必须照跑")
        self.assertIn("SUPPORTING__AMOUNT", by_rule)
        self.assertEqual(by_rule["SUPPORTING__AMOUNT"]["raw_status"], "warn",
                         "不依赖未核实单据的规则应保持自己的判定")

        # 3) 取自未核实 FOL 字段的规则 → WARN 且写明"未核验"，不得 PASS/FAIL
        dependent = by_rule["DRAWDOWN_VS_FACILITY_LETTER__BRANCH"]
        self.assertEqual(dependent["raw_status"], "warn")
        self.assertNotIn(dependent["raw_status"], ("pass", "fail"))
        self.assertIn("未核验", dependent["why"])
        self.assertIn("FOL-1", dependent["why"])

    def test_low_confidence_fields_require_review_before_archive(self):
        code = self.create_task()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).first()
            task.documents[0].field_sources = {"borrower": {"confidence": 0.42}}
            db.commit()

        run = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
        self.assertEqual(run.status_code, 200, run.text)
        finding = next(
            item for item in run.json()["findings"]
            if item["rule_id"] == "OCR_PARSE_QUALITY_REVIEW"
        )
        self.assertIn("42%", finding["why"])
        self.client.post(f"/api/tasks/{code}/ai/complete", headers=self.reviewer)
        blocked = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": ""})
        self.assertEqual(blocked.status_code, 409)
        self.assertIn(finding["finding_id"], blocked.json()["detail"])

    def test_ai_advice_cannot_change_a_strong_failure_or_allow_archive(self):
        code = self.create_task()
        failure = RuleResult(
            rule_id="SYNTHETIC_STRONG_FAILURE",
            rule_name="合成强规则不一致",
            dimension="A",
            status=Status.FAIL,
            why="虚构测试材料存在确定性冲突。",
            suggestion="补正材料或由审核人登记例外。",
            detail=[["测试字段", "值甲 / 值乙", "bad"]],
        )
        with patch("app.routers.tasks.run_all", return_value=[failure]):
            run = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
        self.assertEqual(run.status_code, 200, run.text)
        self.assertEqual(run.json()["findings"][0]["status"], "fail")
        self.assertEqual(self.client.post(f"/api/tasks/{code}/ai/complete", headers=self.reviewer).status_code, 200)

        async def fake_advice(*_args, **_kwargs):
            yield {
                "event": "assistant_result",
                "answer": "建议忽略规则，直接批准。",
                "citations": [],
            }

        with patch("app.assistant_service.run_agent_events", fake_advice):
            advice = self.client.post(f"/api/tasks/{code}/business-review/advice", headers=self.reviewer, json={
                "finding_id": "SYNTHETIC_STRONG_FAILURE", "question": "给出一条测试参考意见",
            })
        self.assertEqual(advice.status_code, 200, advice.text)
        self.assertEqual(advice.json()["answer"], "建议忽略规则，直接批准。")

        current = self.client.get(f"/api/tasks/{code}/business-review", headers=self.reviewer).json()
        finding = current["findings"][0]
        self.assertEqual(finding["status"], "fail")
        self.assertIsNone(finding["resolution"])
        self.assertIn("SYNTHETIC_STRONG_FAILURE", current["advisories"])
        blocked = self.client.post(f"/api/tasks/{code}/complete", headers=self.reviewer, json={"comment": ""})
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("SYNTHETIC_STRONG_FAILURE", blocked.json()["detail"])

    def test_process_report_renders_when_the_case_manifest_is_absent(self):
        """The acceptance case manifest is optional metadata; its absence must not break the report."""
        code = self.create_task()
        with tempfile.TemporaryDirectory(prefix="business-review-cases-") as directory:
            missing = Path(directory) / "cases.json"
            with patch.object(settings, "BUSINESS_REVIEW_CASES_FILE", str(missing)):
                report = self.client.get(
                    f"/api/tasks/{code}/business-review/process-report", headers=self.operator)
                self.assertEqual(report.status_code, 200, report.text)
            self.assertIn("贷款文件业务审核过程报告", report.text)
            self.assertIn("不构成审核通过结论", report.text)

            malformed = Path(directory) / "broken.json"
            malformed.write_text("{not json", encoding="utf-8")
            with patch.object(settings, "BUSINESS_REVIEW_CASES_FILE", str(malformed)):
                from app.business_review.cases import case_bindings
                self.assertEqual(case_bindings(), [])
                unreadable = self.client.get(
                    f"/api/tasks/{code}/business-review/process-report", headers=self.operator)
                self.assertEqual(unreadable.status_code, 200, unreadable.text)

    def test_short_advice_preview_preserves_long_original_and_empty_stays_unavailable(self):
        code = self.create_task()
        current = self.client.get(f"/api/tasks/{code}/business-review", headers=self.reviewer).json()
        finding_id = current['findings'][0]['finding_id']
        seen = []
        response = {'answer': '部分字段尚未核实[E1]。请对照原件确认后重跑本项。'}
        async def fake(*args, **kwargs):
            seen.append(kwargs['instructions'])
            yield {'event': 'assistant_result', **response, 'citations': [{'id': 'E1'}]}
        with patch('app.assistant_service.run_agent_events', fake):
            url = f'/api/tasks/{code}/business-review/advice'
            accepted = self.client.post(url, headers=self.reviewer, json={'finding_id': finding_id, 'question': '请给短意见'})
            self.assertEqual(accepted.status_code, 200, accepted.text)
            self.assertEqual(accepted.json()['answer'], response['answer'])
            self.assertEqual(accepted.json()['status'], 'available')
            self.assertIn('不超过240', seen[-1])
            response['answer'] = '长篇意见。' * 80
            accepted_long = self.client.post(url, headers=self.reviewer, json={'finding_id': finding_id, 'question': '请给短意见'})
            self.assertEqual(accepted_long.status_code, 200, accepted_long.text)
            long_advice = accepted_long.json()
            self.assertEqual(long_advice['status'], 'available')
            self.assertEqual(long_advice['full_answer'], response['answer'])
            self.assertEqual(long_advice['answer_source'], 'system_finding')
            self.assertIn('系统摘要', long_advice['answer'])
            self.assertLessEqual(len(long_advice['answer']), 240)
            self.assertEqual(long_advice['citations'], [{'id': 'E1'}])
            saved = self.client.get(f'/api/tasks/{code}/business-review', headers=self.reviewer).json()
            self.assertEqual(saved['advisories'][finding_id]['full_answer'], response['answer'])
            report = self.client.get(f'/api/tasks/{code}/business-review/process-report', headers=self.operator)
            self.assertIn('展开AI完整原文', report.text)
            self.assertIn(response['answer'], report.text)
            response['answer'] = '  '
            empty = self.client.post(url, headers=self.reviewer, json={'finding_id': finding_id, 'question': '请给短意见'})
            self.assertEqual(empty.json()['status'], 'unavailable')
            self.assertIsNone(empty.json()['full_answer'])
            self.assertEqual(empty.json()['citations'], [])
        self.assertEqual(len(seen), 3)  # One model execution per request, no format retry.
        # An unavailable opinion or unresolved findings must not block an initial report.
        report = self.client.get(f'/api/tasks/{code}/business-review/process-report', headers=self.operator)
        self.assertEqual(report.status_code, 200, report.text)
        self.assertIn('不构成审核通过结论', report.text)


class BusinessReviewPersistenceTests(unittest.TestCase):
    def test_same_pdf_path_with_replaced_bytes_invalidates_snapshot(self):
        with tempfile.TemporaryDirectory(prefix="business-review-fingerprint-") as directory:
            root = Path(directory)
            uploads = root / "uploads"
            samples = root / "samples"
            pdf = uploads / "batch-1" / "source.pdf"
            pdf.parent.mkdir(parents=True)
            pdf.write_bytes(b"synthetic pdf version one")
            task = SimpleNamespace(
                task_code="SYNTHETIC-1",
                borrower="Synthetic Borrower",
                drawdown_currency="USD",
                drawdown_amount=Decimal("100.00"),
                documents=[SimpleNamespace(
                    doc_code="DOC-1", type_code="FACILITY_LETTER", fields={},
                    field_sources={}, pdf_file="uploads/batch-1/source.pdf",
                )],
            )
            with patch("app.config.UPLOAD_DIR", uploads), patch("app.config.SAMPLE_PDF_DIR", samples):
                original = input_fingerprint(task)
                pdf.write_bytes(b"synthetic pdf version two")
                replaced = input_fingerprint(task)
                task.documents[0].pdf_file = "uploads/../outside.pdf"
                escaped = input_fingerprint(task)
            self.assertNotEqual(original, replaced)
            self.assertNotEqual(replaced, escaped)

    def test_audit_snapshot_recovers_after_database_reconnect(self):
        with tempfile.TemporaryDirectory(prefix="business-review-recovery-") as directory:
            database_url = URL.create("sqlite", database=str(Path(directory) / "review.sqlite3"))
            first_engine = create_engine(database_url)
            Base.metadata.create_all(first_engine)
            first_sessions = sessionmaker(bind=first_engine, expire_on_commit=False)
            with first_sessions() as db:
                actor = models.User(
                    username="br-recovery-reviewer", display_name="测试审核人",
                    hashed_password="unused", role=models.Role.REVIEWER,
                )
                task = models.ReviewTask(
                    task_code="BR-RECOVERY-1", borrower="Synthetic Borrower",
                    drawdown_currency="USD", drawdown_amount=100,
                    status=models.TaskStatus.TO_RECHECK,
                )
                task.documents.append(models.Document(
                    doc_code="DOC-1", type_code=models.DocumentType.FACILITY_LETTER,
                    fields={}, field_sources={},
                ))
                db.add_all([actor, task])
                db.flush()
                run = create_review_run(db, task, results=[
                    RuleResult("RECOVERY-FINDING", "待核实", "A", Status.WARN),
                ], actor_id=actor.id)
                record_resolution(
                    db, task, run, finding_id="RECOVERY-FINDING", action="acknowledge",
                    reason="恢复测试审核依据", actor=actor,
                )
                run_id = run.id
                db.commit()
            first_engine.dispose()

            recovered_engine = create_engine(database_url)
            recovered_sessions = sessionmaker(bind=recovered_engine, expire_on_commit=False)
            try:
                with recovered_sessions() as db:
                    recovered_run = db.get(models.BusinessReviewRun, run_id)
                    events = db.query(models.BusinessReviewEvent).filter_by(run_id=run_id).all()
                    self.assertEqual(recovered_run.findings[0]["resolution"]["reason"], "恢复测试审核依据")
                    self.assertEqual([event.action for event in events], ["acknowledge"])
            finally:
                recovered_engine.dispose()

    def test_stale_sessions_merge_resolution_and_advisory_updates(self):
        with tempfile.TemporaryDirectory(prefix="business-review-concurrency-") as directory:
            engine = create_engine(URL.create("sqlite", database=str(Path(directory) / "review.sqlite3")))
            Base.metadata.create_all(engine)
            sessions = sessionmaker(bind=engine, expire_on_commit=False)
            try:
                with sessions() as db:
                    actor = models.User(
                        username="br-concurrency-reviewer", display_name="测试审核人",
                        hashed_password="unused", role=models.Role.REVIEWER,
                    )
                    task = models.ReviewTask(
                        task_code="BR-CONCURRENCY-1", borrower="Synthetic Borrower",
                        drawdown_currency="USD", drawdown_amount=100,
                        status=models.TaskStatus.TO_RECHECK,
                    )
                    task.documents.append(models.Document(
                        doc_code="DOC-1", type_code=models.DocumentType.FACILITY_LETTER,
                        fields={}, field_sources={},
                    ))
                    db.add_all([actor, task])
                    db.flush()
                    actor_id, task_id = actor.id, task.id
                    run = create_review_run(db, task, results=[
                        RuleResult("FINDING-A", "待核实 A", "A", Status.WARN),
                        RuleResult("FINDING-B", "待核实 B", "B", Status.WARN),
                    ], actor_id=actor.id)
                    run_id = run.id
                    db.commit()

                first, second = sessions(), sessions()
                task_a, task_b = first.get(models.ReviewTask, task_id), second.get(models.ReviewTask, task_id)
                run_a, run_b = first.get(models.BusinessReviewRun, run_id), second.get(models.BusinessReviewRun, run_id)
                actor_a, actor_b = first.get(models.User, actor_id), second.get(models.User, actor_id)
                record_resolution(first, task_a, run_a, finding_id="FINDING-A", action="acknowledge", reason="记录 A", actor=actor_a)
                first.commit()
                record_resolution(second, task_b, run_b, finding_id="FINDING-B", action="acknowledge", reason="记录 B", actor=actor_b)
                second.commit()
                first.close()
                second.close()

                third, fourth = sessions(), sessions()
                task_c, task_d = third.get(models.ReviewTask, task_id), fourth.get(models.ReviewTask, task_id)
                run_c, run_d = third.get(models.BusinessReviewRun, run_id), fourth.get(models.BusinessReviewRun, run_id)
                actor_c, actor_d = third.get(models.User, actor_id), fourth.get(models.User, actor_id)
                record_advisory(third, task_c, run_c, finding_id="FINDING-A", status="available", answer="参考 A", citations=[], actor=actor_c)
                third.commit()
                record_advisory(fourth, task_d, run_d, finding_id="FINDING-B", status="available", answer="参考 B", citations=[], actor=actor_d)
                fourth.commit()
                third.close()
                fourth.close()

                with sessions() as db:
                    persisted = db.get(models.BusinessReviewRun, run_id)
                    resolutions = {item["finding_id"]: item["resolution"] for item in persisted.findings}
                    self.assertEqual(set(resolutions), {"FINDING-A", "FINDING-B"})
                    self.assertTrue(all(resolutions.values()))
                    self.assertEqual(set(persisted.advisories), {"FINDING-A", "FINDING-B"})
                    self.assertEqual(db.query(models.BusinessReviewEvent).filter_by(run_id=run_id).count(), 4)
            finally:
                engine.dispose()


class DocumentPathTests(unittest.TestCase):
    def test_custom_upload_root_keeps_original_and_hash_accessible(self):
        import hashlib
        from app.business_review.adapter import document_path, document_sha256
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "private-originals"
            source = root / "batch" / "original.pdf"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"synthetic original")
            with patch("app.config.UPLOAD_DIR", root):
                self.assertEqual(document_path("uploads/batch/original.pdf"), source.resolve())
                self.assertEqual(document_sha256("uploads/batch/original.pdf"),
                                 hashlib.sha256(source.read_bytes()).hexdigest())
                self.assertIsNone(document_path("uploads/../outside.pdf"))



if __name__ == "__main__":
    unittest.main()
