"""人工改判通过必须留痕：理由必填 + 记操作人 + 落审计事件。"""
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import Base, get_db
from app.main import app
from app.security import create_access_token


class AiResolveAuditTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add_all([
                models.User(username="ar-operator", display_name="经办人", hashed_password="unused", role=models.Role.OPERATOR),
                models.User(username="ar-reviewer", display_name="审核员甲", hashed_password="unused", role=models.Role.REVIEWER),
                models.Customer(customer_no="AR0001", name="留痕测试企业"),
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
        self.operator = {"Authorization": "Bearer " + create_access_token("ar-operator", "operator")}
        self.reviewer = {"Authorization": "Bearer " + create_access_token("ar-reviewer", "reviewer")}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.engine_patch.stop()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def start_review(self) -> str:
        created = self.client.post("/api/tasks", headers=self.operator, json={
            "customer_no": "AR0001", "borrower": "留痕测试企业",
            "drawdown_currency": "USD", "drawdown_amount": None,
            "documents": [{"doc_code": "FOL-1", "type_code": "FACILITY_LETTER",
                           "fields": {"borrower": "留痕测试企业", "currency": "USD"}}],
        })
        self.assertEqual(created.status_code, 201, created.text)
        code = created.json()["task_code"]
        session = self.client.post(f"/api/tasks/{code}/ai/start", headers=self.reviewer)
        self.assertEqual(session.status_code, 200, session.text)
        pendings = session.json()["pendings"]
        self.assertTrue(pendings, "本用例需要至少一个待处置项")
        first = pendings[0]
        return code, (first.get("id") or first.get("pending_id") or first.get("rule_id"))

    def test_改判通过缺理由也放行但必须留痕(self):
        """用户口径：改判通过的理由可空，但"谁改判的"必须自动留痕，并标出未填理由。"""
        code, pending_id = self.start_review()
        accepted = self.client.post(f"/api/tasks/{code}/ai/resolve", headers=self.reviewer,
                                    json={"pending_id": pending_id, "kind": "accept", "comment": "   "})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["new_status"], "pass")

        with self.sessions() as db:
            task_id = db.query(models.ReviewTask).filter_by(task_code=code).one().id
            event = db.query(models.BusinessReviewEvent).filter_by(task_id=task_id).one()
        self.assertEqual(event.action, "ai_accept")
        self.assertEqual(event.reason, "", "未填理由时理由为空，不得编造")
        self.assertEqual(event.detail["actor_name"], "审核员甲", "谁改判的必须留痕")
        self.assertFalse(event.detail["reason_provided"], "未填理由要能被筛出来复核")

    def test_改判通过会记下操作人与理由(self):
        code, pending_id = self.start_review()
        accepted = self.client.post(f"/api/tasks/{code}/ai/resolve", headers=self.reviewer,
                                    json={"pending_id": pending_id, "kind": "accept",
                                          "comment": "对照原件确认该处差异无实质影响"})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["new_status"], "pass")

        with self.sessions() as db:
            task_id = db.query(models.ReviewTask).filter_by(task_code=code).one().id
            events = db.query(models.BusinessReviewEvent).filter_by(task_id=task_id).all()
            actor_id = db.query(models.User).filter_by(username="ar-reviewer").one().id
        self.assertEqual(len(events), 1, "改判必须落一条审计事件")
        event = events[0]
        self.assertEqual(event.actor_id, actor_id)
        self.assertIn("无实质影响", event.reason)
        self.assertEqual(event.action, "ai_accept")
        self.assertEqual(event.detail["actor_name"], "审核员甲")
        self.assertEqual(event.detail["new_status"], "pass")

    def test_仅知悉提示不改状态但同样留痕(self):
        code, pending_id = self.start_review()
        acked = self.client.post(f"/api/tasks/{code}/ai/resolve", headers=self.reviewer,
                                 json={"pending_id": pending_id, "kind": "ack", "comment": "已知悉，后续人工复核跟进"})
        self.assertEqual(acked.status_code, 200, acked.text)
        self.assertNotEqual(acked.json()["new_status"], "pass")
        with self.sessions() as db:
            task_id = db.query(models.ReviewTask).filter_by(task_code=code).one().id
            event = db.query(models.BusinessReviewEvent).filter_by(task_id=task_id).one()
        self.assertEqual(event.action, "ai_ack")


if __name__ == "__main__":
    unittest.main()