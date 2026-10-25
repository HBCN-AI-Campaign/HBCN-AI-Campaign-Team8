"""人工核实层：终态只能人工设、只解除阻断、追加式留痕，且绝不改写机器回执 `_parsing`。

契约见 docs/business-review/人工核实层-接口设计-20261025.md（架构师已确认）。
"""
import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import Base, get_db
from app.main import app
from app.security import create_access_token


def _parsing_digest(sessions, code: str) -> str:
    """机器回执的稳定序列化指纹：用于证明"建单后 `_parsing` 逐字节不变"。"""
    with sessions() as db:
        task = db.query(models.ReviewTask).filter_by(task_code=code).one()
        payload = {}
        for doc in task.documents:
            payload[doc.doc_code] = (doc.fields or {}).get("_parsing")
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class FieldVerificationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add_all([
                models.User(username="fv-operator", display_name="经办人甲", hashed_password="unused", role=models.Role.OPERATOR),
                models.User(username="fv-other", display_name="经办人乙", hashed_password="unused", role=models.Role.OPERATOR),
                models.User(username="fv-reviewer", display_name="审核员乙", hashed_password="unused", role=models.Role.REVIEWER),
                models.Customer(customer_no="FV0001", name="核实层测试企业"),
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
        self.operator = {"Authorization": "Bearer " + create_access_token("fv-operator", "operator")}
        self.other = {"Authorization": "Bearer " + create_access_token("fv-other", "operator")}
        self.reviewer = {"Authorization": "Bearer " + create_access_token("fv-reviewer", "reviewer")}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.engine_patch.stop()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def make_task(self) -> tuple[str, int]:
        created = self.client.post("/api/tasks", headers=self.operator, json={
            "customer_no": "FV0001", "borrower": "核实层测试企业",
            "drawdown_currency": "USD", "drawdown_amount": None,
            "documents": [{"doc_code": "DD-1", "type_code": "DRAWDOWN_INSTRUCTION",
                           "fields": {"borrower": "", "purpose": "采购货物"}}],
        })
        self.assertEqual(created.status_code, 201, created.text)
        code = created.json()["task_code"]
        detail = self.client.get(f"/api/tasks/{code}", headers=self.operator)
        self.assertEqual(detail.status_code, 200, detail.text)
        return code, detail.json()["documents"][0]["id"]

    def post(self, code: str, doc_id: int, items: list[dict], headers=None):
        return self.client.post(
            f"/api/tasks/{code}/documents/{doc_id}/field-verifications",
            headers=headers or self.reviewer, json=items,
        )

    def test_两类终态可分别登记且只追加不覆盖(self):
        code, doc_id = self.make_task()
        first = self.post(code, doc_id, [{
            "field_key": "borrower", "status": "absent_in_source",
            "basis_note": "提款指令原件无借款人字段", "source_ref": "字段识别（授信部分）.xlsx sheet1!A2:A16",
        }])
        self.assertEqual(first.status_code, 200, first.text)

        # 再登记一条 masked：不得覆盖，历史保留，最新态取 id 最大
        second = self.post(code, doc_id, [{
            "field_key": "borrower", "status": "masked_in_source",
            "basis_note": "本次改为认定被 mask", "source_ref": "组织方 checklist 随附原件",
        }])
        self.assertEqual(second.status_code, 200, second.text)

        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            rows = (db.query(models.FieldVerification)
                    .filter_by(task_id=task.id, doc_id=doc_id, field_key="borrower")
                    .order_by(models.FieldVerification.id.asc()).all())
            self.assertEqual(len(rows), 2, "追加式：两条都要在，不许无痕覆盖")
            self.assertEqual(rows[0].status.value, "absent_in_source")
            self.assertEqual(rows[1].status.value, "masked_in_source")
            self.assertEqual(rows[0].basis_note, "提款指令原件无借款人字段")
            self.assertEqual(rows[0].source_ref, "字段识别（授信部分）.xlsx sheet1!A2:A16")

        listed = self.client.get(f"/api/tasks/{code}/field-verifications", headers=self.reviewer)
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        self.assertEqual(len(body), 1, "只读端返回当前有效态（每字段一条）")
        self.assertEqual(body[0]["status"], "masked_in_source")
        self.assertEqual(body[0]["actor_name"], "审核员乙", "必须能看出是谁设的")

    def test_终态必须带出处_否则拒绝(self):
        code, doc_id = self.make_task()
        for status_value in ("absent_in_source", "masked_in_source"):
            refused = self.post(code, doc_id, [{"field_key": "purpose", "status": status_value, "source_ref": "   "}])
            self.assertEqual(refused.status_code, 400, refused.text)
            self.assertIn("出处", refused.json()["detail"])
        # confirmed 可空出处（沿用既有语义）
        ok = self.post(code, doc_id, [{"field_key": "purpose", "status": "confirmed",
                                       "basis_note": "对照原件确认为采购货物"}])
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_整批校验先于落库_不产生半写(self):
        code, doc_id = self.make_task()
        bad = self.post(code, doc_id, [
            {"field_key": "purpose", "status": "confirmed", "basis_note": "第一条合法"},
            {"field_key": "borrower", "status": "absent_in_source", "source_ref": ""},
        ])
        self.assertEqual(bad.status_code, 400, bad.text)
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            count = db.query(models.FieldVerification).filter_by(task_id=task.id).count()
        self.assertEqual(count, 0, "整批校验失败时不得写入任何一条")

    def test_设置终态不改写机器回执_parsing(self):
        """架构师要求的可复现证明：前后稳定序列化 + sha256 必须相同。"""
        code, doc_id = self.make_task()
        before = _parsing_digest(self.sessions, code)
        ok = self.post(code, doc_id, [{
            "field_key": "borrower", "status": "absent_in_source",
            "basis_note": "规格里无此字段", "source_ref": "字段识别（授信部分）.xlsx sheet1!A2:A16",
        }])
        self.assertEqual(ok.status_code, 200, ok.text)
        after = _parsing_digest(self.sessions, code)
        self.assertEqual(before, after, "机器回执 `_parsing` 必须逐字节不变（不可变证据）")

    def test_无权者与非本人经办人被拒(self):
        code, doc_id = self.make_task()
        item = [{"field_key": "borrower", "status": "absent_in_source", "source_ref": "x!A1"}]
        # 非提交人的经办人
        self.assertEqual(self.post(code, doc_id, item, headers=self.other).status_code, 403)
        # 提交人本人可以
        self.assertEqual(self.post(code, doc_id, item, headers=self.operator).status_code, 200)

    def test_解析模块不得写人工核实层(self):
        """结构性佐证：解析层代码里不得出现对本层的写入（模型不得设置终态）。"""
        root = Path(__file__).resolve().parents[1] / "app" / "parsing"
        offenders = []
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "FieldVerification" in text or "field_verifications" in text:
                offenders.append(str(path.relative_to(root)))
        self.assertEqual(offenders, [], f"解析层不得引用人工核实层：{offenders}")


if __name__ == "__main__":
    unittest.main()