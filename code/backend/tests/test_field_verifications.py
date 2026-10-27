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

    def install_projected_fields(self, doc_id):
        from app.parsing.rule_fields import project_rule_fields
        fields = {"borrower": "旧借款人", "purpose": "采购货物", "_parsing": {
            "fields": {"borrower": {"status": "accepted", "final_value": "旧借款人",
                                      "machine": {"label": "借款人", "value": "旧借款人"}}},
            "unresolved_required": [], "unresolved_fields": [], "document_errors": [],
        }}
        fields["_rule_fields"] = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)
        with self.sessions() as db:
            db.get(models.Document, doc_id).fields = fields
            db.commit()

    def input_digest(self, code):
        from app.business_review.service import input_fingerprint
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            return input_fingerprint(task)

    def test_confirmed_conflict_reaches_rules_after_same_value_or_changed_value(self):
        from copy import deepcopy
        from app.parsing.rule_fields import project_rule_fields
        from app.business_review.service import eager_load_verifications
        from app.business_review.verifications import effective_statuses
        from app.rule_engine.runner import build_bundle
        for replacement in (None, '200'):
            with self.subTest(replacement=replacement):
                code, doc_id = self.make_task()
                fields = {'amount': '100', 'other_amount': '300', '_parsing': {'fields': {
                    'amount': {'status': 'needs_review', 'final_value': '100'},
                    'other_amount': {'status': 'needs_review', 'final_value': '300',
                                     'machine': {'label': '提款金额'}}}}}
                fields['_rule_fields'] = project_rule_fields('DRAWDOWN_INSTRUCTION', fields)
                self.assertEqual(fields['_rule_fields']['amount']['status'], 'conflict')
                receipt = deepcopy(fields['_parsing'])
                with self.sessions() as db:
                    db.get(models.Document, doc_id).fields = fields
                    db.commit()
                if replacement is not None:
                    changed = self.client.patch(f'/api/tasks/{code}/documents/{doc_id}/fields',
                        headers=self.operator, json={'updates': [{'field_key': 'amount', 'value': replacement}]})
                    self.assertEqual(changed.status_code, 200, changed.text)
                confirmed = self.post(code, doc_id, [{'field_key': 'amount', 'status': 'confirmed'}])
                self.assertEqual(confirmed.status_code, 200, confirmed.text)
                with self.sessions() as db:
                    task = db.query(models.ReviewTask).filter_by(task_code=code).one()
                    eager_load_verifications(db, task)
                    doc = task.documents[0]
                    self.assertEqual(effective_statuses(doc)['amount'], 'confirmed')
                    original_fields = deepcopy(doc.fields)
                    projected = build_bundle([doc]).first('DRAWDOWN_INSTRUCTION')
                    self.assertEqual(projected['amount'], replacement or '100')
                    self.assertEqual(projected['_rule_fields']['amount']['status'], 'confirmed')
                    self.assertEqual(doc.fields, original_fields)
                    self.assertEqual(doc.fields['_parsing'], receipt)
                    # Editing the confirmed value again expires the assertion;
                    # the current value remains usable by AI, without inheriting confirmation.
                    doc.fields = {**doc.fields, 'amount': '400'}
                    self.assertNotIn('amount', effective_statuses(doc))
                    self.assertEqual(build_bundle([doc]).first('DRAWDOWN_INSTRUCTION')['amount'], '400')

    def test_correct_confirm_correct_again_expires_binding_and_records_edits(self):
        code, doc_id = self.make_task()
        self.install_projected_fields(doc_id)
        url = f"/api/tasks/{code}/documents/{doc_id}/fields"
        changed = self.client.patch(url, headers=self.operator,
            json={"updates": [{"field_key": "borrower", "value": "新借款人"}]})
        self.assertEqual(changed.status_code, 200, changed.text)
        confirmed = self.post(code, doc_id, [{"field_key": "borrower", "status": "confirmed"}])
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["documents"][0]["verification_statuses"]["borrower"], "confirmed")
        changed = self.client.patch(url, headers=self.operator,
            json={"updates": [{"field_key": "borrower", "value": "另一借款人"}]})
        self.assertEqual(changed.status_code, 200, changed.text)
        doc = changed.json()["documents"][0]
        self.assertNotIn("borrower", doc["verification_statuses"])
        self.assertEqual(doc["field_decisions"]["borrower"]["verification_status"], "needs_review")
        self.assertEqual(len(doc["fields"]["_field_edits"]), 2)
        current = self.client.get(f"/api/tasks/{code}/field-verifications", headers=self.operator)
        self.assertFalse(current.json()[0]["is_current"])

    def assert_corrected_bundle(self, code, doc_id, receipt_digest):
        from app.rule_engine.runner import build_bundle, _field_state
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            self.assertEqual(doc.fields["borrower"], "新借款人")
            self.assertEqual(build_bundle([doc]).first("DRAWDOWN_INSTRUCTION")["borrower"], "新借款人")
            self.assertIn("borrower", _field_state(doc.fields, {})[1], "更正不等于人工确认")
        self.assertEqual(_parsing_digest(self.sessions, code), receipt_digest)

    def test_field_correction_refreshes_rule_projection_without_mutating_receipt(self):
        code, doc_id = self.make_task()
        self.install_projected_fields(doc_id)
        digest = _parsing_digest(self.sessions, code)
        response = self.client.patch(f"/api/tasks/{code}/documents/{doc_id}/fields",
            headers=self.reviewer, json={"updates": [{"field_key": "borrower", "value": "新借款人"}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_corrected_bundle(code, doc_id, digest)

    def test_supplement_refreshes_rule_projection_without_mutating_receipt(self):
        code, doc_id = self.make_task()
        self.install_projected_fields(doc_id)
        digest = _parsing_digest(self.sessions, code)
        self.assertEqual(self.client.post(f"/api/tasks/{code}/return", headers=self.reviewer,
                                         json={"comment": "补件"}).status_code, 200)
        response = self.client.post(f"/api/tasks/{code}/supplement", headers=self.operator,
            json={"input_digest": self.input_digest(code), "field_updates": [{"doc_code": "DD-1", "field_key": "borrower", "value": "新借款人"}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_corrected_bundle(code, doc_id, digest)

    def test_editing_endpoints_reject_server_metadata(self):
        code, doc_id = self.make_task()
        for key in ("_parsing", "_rule_fields"):
            with self.subTest(key=key):
                response = self.client.patch(f"/api/tasks/{code}/documents/{doc_id}/fields",
                    headers=self.reviewer, json={"updates": [{"field_key": key, "value": {}}]})
                self.assertEqual(response.status_code, 400, response.text)
        self.client.post(f"/api/tasks/{code}/return", headers=self.reviewer, json={})
        response = self.client.post(f"/api/tasks/{code}/supplement", headers=self.operator,
            json={"input_digest": self.input_digest(code), "field_updates": [{"doc_code": "DD-1", "field_key": "_parsing", "value": {}}]})
        self.assertEqual(response.status_code, 422, response.text)

    def test_manual_task_cannot_supply_a_rule_projection(self):
        from app.parsing.jobs import verified_document
        from app.schemas import DocumentIn
        fields, _ = verified_document(DocumentIn(doc_code="DD", type_code="DRAWDOWN_INSTRUCTION",
            fields={"borrower": "实际值", "_rule_fields": {"borrower": {"value": "伪造值"}}}), 1)
        self.assertNotIn("_rule_fields", fields)
        self.assertIn("NO_SERVER_PARSING_RECEIPT", fields["_parsing"]["document_errors"])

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

    def test_单据对象暴露核实层_且门禁契约成立(self):
        """门禁按 `doc.field_verifications` 取当前态（runner._verification_latest）。

        这条锁的是**跨模块接口**：只把记录存进独立表还不够，必须挂到单据对象上，
        否则终态对门禁完全无效（实测踩过：写入 200 但规则状态不变）。
        """
        from app.rule_engine.runner import _field_state, _verification_latest

        code, doc_id = self.make_task()
        self.post(code, doc_id, [{
            "field_key": "borrower", "status": "absent_in_source",
            "basis_note": "原件无此字段", "source_ref": "字段识别（授信部分）.xlsx sheet1!A2:A16",
        }])
        with self.sessions() as db:
            doc = db.query(models.Document).filter_by(id=doc_id).one()
            rows = doc.field_verifications
            self.assertEqual(len(rows), 1, "ORM 必须把核实层挂到单据对象上，门禁才读得到")
            self.assertEqual(rows[0].field_key, "borrower")
            self.assertEqual(rows[0].status.value, "absent_in_source")

            latest = _verification_latest([doc])
            self.assertEqual(latest[0], {"borrower": "absent_in_source"})

            # 契约：终态**解除阻断**，但**进 no_pass**（不得升格为通过）
            fields = {"_parsing": {"unresolved_required": ["borrower", "purpose"],
                                   "unresolved_fields": [], "document_errors": []},
                      "borrower": "", "purpose": ""}
            blocking, no_pass = _field_state(fields, latest[0])
            self.assertNotIn("borrower", blocking, "终态必须解除阻断")
            self.assertIn("purpose", blocking, "未核实的其它字段仍应阻断")
            self.assertIn("borrower", no_pass, "终态字段不得判 PASS")

    def test_回执错误不可被终态解除(self):
        """`document_errors` 是机器证据：该单据全部字段都不得 PASS，且不在 blocking 里被终态清掉。"""
        from app.rule_engine.runner import _field_state

        fields = {"_parsing": {"unresolved_required": [], "unresolved_fields": [],
                               "document_errors": [{"page": 7, "code": "SEMANTIC_OUTPUT_TRUNCATED"}]},
                  "borrower": "x", "facility_amount": "y"}
        verification = {"borrower": "absent_in_source", "facility_amount": "confirmed"}
        blocking, no_pass = _field_state(fields, verification)
        self.assertEqual({"borrower", "facility_amount"} - no_pass, set(),
                         "有回执错误时该单据所有字段都不得 PASS")
        self.assertEqual(blocking, set(), "终态与已确认字段都不应再阻断")

    def test_调用方预加载后_规则层访问核实层不触发查询(self):
        """契约（架构师 2026-10-25）：规则层只读已加载好的属性，**不得触发查询**。

        `Document.field_verifications` 默认惰性加载，访问会把一次查询偷推进规则层；
        因此由调用方（`eager_load_verifications`）预加载。这条用 SQLAlchemy 事件
        计数来证明"访问期间零查询"。
        """
        from sqlalchemy import event
        from app.business_review.service import eager_load_verifications

        code, doc_id = self.make_task()
        self.post(code, doc_id, [{"field_key": "borrower", "status": "absent_in_source", "source_ref": "x!A1"}])
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            eager_load_verifications(db, task)

            queries = []
            def _count(conn, cursor, statement, params, context, executemany):
                queries.append(statement)
            event.listen(self.engine, "before_cursor_execute", _count)
            try:
                seen = {doc.doc_code: [r.field_key for r in doc.field_verifications] for doc in task.documents}
            finally:
                event.remove(self.engine, "before_cursor_execute", _count)

            self.assertEqual(queries, [], "规则层访问核实层不得触发任何查询")
            self.assertEqual(seen.get("DD-1"), ["borrower"], "预加载后应能读到记录")

    def test_未预加载时访问才会查询_说明契约为何必需(self):
        """反证：不预加载就会产生查询——这正是契约要求调用方预加载的原因。"""
        from sqlalchemy import event

        code, doc_id = self.make_task()
        self.post(code, doc_id, [{"field_key": "borrower", "status": "absent_in_source", "source_ref": "x!A1"}])
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            queries = []
            def _count(conn, cursor, statement, params, context, executemany):
                queries.append(statement)
            event.listen(self.engine, "before_cursor_execute", _count)
            try:
                for doc in task.documents:
                    _ = list(doc.field_verifications)
            finally:
                event.remove(self.engine, "before_cursor_execute", _count)
            self.assertTrue(queries, "惰性加载会在访问时查询（故调用方必须先预加载）")


if __name__ == "__main__":
    unittest.main()
