"""审核报告导出：过程报告可下载、最终报告受未决项阻断、口径必须写明"不得据以放行"。

报告渲染器来自预览线（`lfc-preview:app/business_review/report.py`），本用例锁的是
**诚实口径适配**那部分（计数含 `requires_resolution`、待核实提示、历史版本提示）。
"""
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.business_review.service import latest_review_run
from app.database import Base, get_db
from app.main import app
from app.security import create_access_token


class BusinessReviewReportTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add_all([
                models.User(username="rp-operator", display_name="经办人甲", hashed_password="unused", role=models.Role.OPERATOR),
                models.User(username="rp-reviewer", display_name="审核人甲", hashed_password="unused", role=models.Role.REVIEWER),
                models.Customer(customer_no="RP0001", name="报告测试企业"),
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
        self.operator = {"Authorization": "Bearer " + create_access_token("rp-operator", "operator")}
        self.reviewer = {"Authorization": "Bearer " + create_access_token("rp-reviewer", "reviewer")}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.engine_patch.stop()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def make_reviewed_task(self) -> str:
        created = self.client.post("/api/tasks", headers=self.operator, json={
            "customer_no": "RP0001", "borrower": "报告测试企业",
            "drawdown_currency": "USD", "drawdown_amount": None,
            "documents": [{"doc_code": "FOL-1", "type_code": "FACILITY_LETTER",
                           "fields": {"borrower": "", "currency": "USD"}}],
        })
        self.assertEqual(created.status_code, 201, created.text)
        code = created.json()["task_code"]
        ran = self.client.post(f"/api/tasks/{code}/business-review/run", headers=self.reviewer)
        self.assertEqual(ran.status_code, 200, ran.text)
        return code

    def test_过程报告可下载_且写明待核实与不得据以放行(self):
        code = self.make_reviewed_task()
        resp = self.client.get(f"/api/tasks/{code}/business-review/process-report", headers=self.reviewer)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIn("text/html", resp.headers["content-type"])
        self.assertIn(f'filename="business-review-process-{code}.html"', resp.headers["content-disposition"])
        html = resp.text
        # 诚实口径（硬约束）：结论先行 + 计数含"需人工处置" + 不得据以放行 + 所依据的审核版本
        for must in ("结论先行：", "需人工处置", "本报告含", "未决项未计入通过", "不得据以放行", "审核输入指纹"):
            self.assertIn(must, html, f"报告缺少必需口径：{must}")

    def test_未归档任务不能导出最终报告(self):
        code = self.make_reviewed_task()
        resp = self.client.get(f"/api/tasks/{code}/business-review/report", headers=self.reviewer)
        self.assertEqual(resp.status_code, 409)
        self.assertIn("归档", resp.json()["detail"])

    def test_材料已变化时渲染器写明基于历史版本(self):
        """路由层 `_current_business_run` 会直接 409 拦截陈旧 run；
        这里直接测渲染器，锁住"若被调用也绝不把旧版本当当前结论"。"""
        from app.business_review.report import render_business_review_report

        code = self.make_reviewed_task()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            run = latest_review_run(db, task.id)
            current_html = render_business_review_report(task, run, is_current=True)
            stale_html = render_business_review_report(task, run, is_current=False)
        self.assertNotIn("基于历史版本", current_html)
        self.assertIn("基于历史版本", stale_html)
        self.assertIn("不得据以放行", stale_html)

    def test_过程报告不得把未决项呈现为通过(self):
        """待处置项计数必须真实反映 findings（防"只剩一屏通过"的假象）。"""
        code = self.make_reviewed_task()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            run = latest_review_run(db, task.id)
            findings = run.findings or []
            expected = sum(1 for f in findings if f.get("requires_resolution") and f.get('rule_no'))
        resp = self.client.get(f"/api/tasks/{code}/business-review/process-report", headers=self.reviewer)
        self.assertIn(f"需人工处置 {expected}", resp.text)


if __name__ == "__main__":
    unittest.main()
