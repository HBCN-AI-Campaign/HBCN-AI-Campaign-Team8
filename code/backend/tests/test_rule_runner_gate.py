"""规则执行器门禁：未核实字段的访问追踪（fail-closed）四条回归。

依据架构师会话裁定 A + 硬要求：
  - 取自未核实字段的规则必须降为 WARN（不得 PASS/FAIL），依据 `AGENTS.md:25`、`AGENTS.md:40`；
  - **任何无法归因到具体字段的读取路径（items()/values()/迭代/dict()/**）必须按
    "整份单据已被触碰"处理**，不得静默漏记（否则会带着未核实数据报 PASS）；
  - 只读已核实字段的规则保持原判（不得过度降级）；
  - 未核实字段的值本身是 None 时仍然降级（访问追踪相对差分比对的唯一优势）。
"""
import unittest
from types import SimpleNamespace

from app.rule_engine.base import RULES, Rule, RuleResult, Status
from app.rule_engine.runner import run_all


class _Probe(Rule):
    """测试探针：按传入的读取方式读一个字段，恒返回 PASS，用于观察是否被降级。"""

    id = "TEST__PROBE"
    name = "访问追踪探针"
    dimension = "Z"

    def __init__(self, reader):
        self._reader = reader
        self.last_value = None

    def evaluate(self, docs):
        doc = docs.first("DRAWDOWN_INSTRUCTION")
        self.last_value = self._reader(doc)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"探针读到 {self.last_value!r}")


def _doc(fields, parsing=None, doc_code="DD-1", verifications=None):
    data = dict(fields)
    if parsing is not None:
        data["_parsing"] = parsing
    doc = SimpleNamespace(id=1, doc_code=doc_code, type_code="DRAWDOWN_INSTRUCTION",
                           fields=data, field_sources={},
                           field_verifications=list(verifications or []))
    # These fixtures represent newly recorded human assertions, not unbound
    # historical rows. Historical expiry is covered in test_verification_binding.
    from app.business_review.verifications import _binding
    if verifications:
        data["_field_verification_bindings"] = {
            str(row.id): _binding(doc, row.field_key) for row in verifications}
    return doc


def _vrec(rec_id, field_key, status):
    return SimpleNamespace(id=rec_id, field_key=field_key, status=status)


class RuleRunnerGateTests(unittest.TestCase):
    def setUp(self):
        self._saved = list(RULES)

    def tearDown(self):
        RULES[:] = self._saved

    def _run(self, reader, documents):
        probe = _Probe(reader)
        RULES.append(probe)
        try:
            results = run_all(documents)
        finally:
            RULES.remove(probe)
        return next(r for r in results if r.rule_id == _Probe.id)

    # 1) .get() 直读未核实字段 → 降为 WARN
    def test_direct_get_of_unverified_field_is_downgraded(self):
        doc = _doc({"purpose": "采购原材料"}, parsing={"unresolved_fields": ["purpose"], "fields": {}})
        result = self._run(lambda d: d.get("purpose"), [doc])
        self.assertEqual(result.status, Status.WARN)
        self.assertIn("未核验不得当作通过", result.why)
        self.assertIn("DD-1", result.why)

    # 2) .items() / 迭代 / dict() 读未核实字段 → 同样降为 WARN（fail-closed 生效）
    def test_bulk_read_paths_are_downgraded(self):
        for label, reader in [
            ("items", lambda d: list(d.items())),
            ("values", lambda d: list(d.values())),
            ("iter", lambda d: [k for k in d]),
            ("dict()", lambda d: dict(d)),
            ("**", lambda d: {**d}),
        ]:
            with self.subTest(path=label):
                doc = _doc({"purpose": "采购原材料"}, parsing={"unresolved_fields": ["purpose"], "fields": {}})
                result = self._run(reader, [doc])
                self.assertEqual(result.status, Status.WARN, f"{label} 路径未降级")

    # 3) 只读已核实字段 → 保持 PASS（不得过度降级）
    def test_reading_only_verified_fields_keeps_pass(self):
        doc = _doc({"currency": "USD", "purpose": "采购原材料"},
                   parsing={"unresolved_fields": ["purpose"], "fields": {"currency": {"final_value": "USD"}}})
        result = self._run(lambda d: d.get("currency"), [doc])
        self.assertEqual(result.status, Status.PASS, result.why)

    # 4) 未核实字段的值本身是 None → 仍降为 WARN
    def test_unverified_field_with_none_value_is_still_downgraded(self):
        doc = _doc({"purpose": None}, parsing={"unresolved_fields": ["purpose"], "fields": {}})
        result = self._run(lambda d: d.get("purpose"), [doc])
        self.assertEqual(result.status, Status.WARN)
        self.assertIn("未核验不得当作通过", result.why)

    # 附：仅做"判空"（规则里大量 `if not fol:` 前置守卫）不暴露字段值 → 不得触发整份降级
    def test_truthiness_check_alone_does_not_downgrade(self):
        doc = _doc({"currency": "USD", "purpose": "采购原材料"},
                   parsing={"unresolved_fields": ["purpose"], "fields": {"currency": {"final_value": "USD"}}})
        result = self._run(lambda d: bool(d) and d.get("currency"), [doc])
        self.assertEqual(result.status, Status.PASS, result.why)

    # 附：显式 len() 仍按"整份被触碰"处理（保守，不漏放 PASS）
    def test_explicit_len_still_marks_whole_document(self):
        doc = _doc({"currency": "USD", "purpose": "采购原材料"},
                   parsing={"unresolved_fields": ["purpose"], "fields": {"currency": {"final_value": "USD"}}})
        result = self._run(lambda d: len(d) and d.get("currency"), [doc])
        self.assertEqual(result.status, Status.WARN, "len() 视为整份读取，应降级")

    # 附：字段被经办人改过（与 final_value 不一致）也按未核实处理
    def test_edited_field_is_treated_as_unverified(self):
        doc = _doc({"purpose": "经办人改过的值"},
                   parsing={"fields": {"purpose": {"final_value": "原件识别值"}}})
        result = self._run(lambda d: d.get("purpose"), [doc])
        self.assertEqual(result.status, Status.WARN)

    # 说明：人工核实层（2026-10-25 已接线）——
    #   `confirmed`/`absent_in_source`/`masked_in_source` 解除阻塞，后两者不得升格为通过；
    #   规则层**只读已加载**的 `Document.field_verifications`，不触发查询（见本文件末条用例）。

    # 附：终态 absent_in_source → 不再阻塞门禁，但消费它的规则不得升格为通过
    def test_absent_in_source_stops_blocking_but_never_passes(self):
        doc = _doc({"purpose": "采购原材料"},
                   parsing={"unresolved_required": ["purpose"], "fields": {}},
                   verifications=[_vrec(1, "purpose", "absent_in_source")])
        probe = _Probe(lambda d: d.get("purpose"))
        RULES.append(probe)
        try:
            results = run_all([doc])
        finally:
            RULES.remove(probe)
        self.assertNotIn("PARSING_READY", [r.rule_id for r in results], "终态不应再阻塞门禁")
        got = next(r for r in results if r.rule_id == _Probe.id)
        self.assertEqual(got.status, Status.WARN, "原件无此字段不得判通过")

    # 附：confirmed → 不再阻塞，且允许正常判 PASS
    def test_confirmed_verification_allows_pass(self):
        doc = _doc({"purpose": "采购原材料"},
                   parsing={"unresolved_required": ["purpose"], "fields": {}},
                   verifications=[_vrec(1, "purpose", "confirmed")])
        probe = _Probe(lambda d: d.get("purpose"))
        RULES.append(probe)
        try:
            results = run_all([doc])
        finally:
            RULES.remove(probe)
        self.assertNotIn("PARSING_READY", [r.rule_id for r in results])
        got = next(r for r in results if r.rule_id == _Probe.id)
        self.assertEqual(got.status, Status.PASS)

    # 附：同一字段多条核实记录 → 取 id 最大的一条为当前态
    def test_latest_verification_record_wins(self):
        doc = _doc({"purpose": "采购原材料"},
                   parsing={"unresolved_required": ["purpose"], "fields": {}},
                   verifications=[_vrec(1, "purpose", "confirmed"),
                                  _vrec(2, "purpose", "absent_in_source")])
        probe = _Probe(lambda d: d.get("purpose"))
        RULES.append(probe)
        try:
            results = run_all([doc])
        finally:
            RULES.remove(probe)
        got = next(r for r in results if r.rule_id == _Probe.id)
        self.assertEqual(got.status, Status.WARN, "应以 id 最大的 absent_in_source 为当前态")

    # 契约（架构师 2026-10-25 硬要求）：run_all 路径内**不得产生任何 SQL**——
    # relationship 默认惰性加载，直接访问会发一条 SELECT；规则层必须"只读已加载的属性"。
    def test_run_all_issues_no_query_when_relationship_not_eager_loaded(self):
        from sqlalchemy import create_engine, event
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from app import models
        from app.database import Base

        engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                               poolclass=StaticPool)
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        task = models.ReviewTask(task_code="T-Q", borrower="测试企业", drawdown_currency="USD")
        db.add(task)
        db.flush()
        task.documents.append(models.Document(
            doc_code="DD-1", type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
            fields={"purpose": "采购原材料", "_parsing": {"unresolved_required": ["purpose"]}},
        ))
        db.commit()
        db.expire_all()
        documents = list(db.query(models.Document).all())  # 未 eager-load → 关系处于 unloaded

        queries = []
        def _count(*_args, **_kwargs):
            queries.append(1)
        event.listen(engine, "before_cursor_execute", _count)
        try:
            results = run_all(documents)
        finally:
            event.remove(engine, "before_cursor_execute", _count)

        self.assertTrue(results, "规则应照跑")
        self.assertEqual(queries, [], "run_all 路径内不得产生任何 SQL")

        # 正对照：直接访问该属性确实会触发一次加载查询 —— 证明上面不是因为"本来就没查询"
        event.listen(engine, "before_cursor_execute", _count)
        try:
            _ = list(documents[0].field_verifications)
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        self.assertEqual(len(queries), 1, "正对照：直接访问应触发一次加载查询")
        db.close()
        engine.dispose()

    # 附：两种阻断原因必须分开表述（审核员下一步动作不同）
    def test_blocking_reasons_are_worded_separately(self):
        # (1) 仅"尚未核实"
        doc = _doc({"purpose": "采购原材料"}, parsing={"unresolved_fields": ["purpose"], "fields": {}})
        got = self._run(lambda d: d.get("purpose"), [doc])
        self.assertIn("尚未核实", got.why)
        self.assertNotIn("已声明原件不存在", got.why)

        # (2) 仅"已声明原件不存在"（终态）→ 必须写明不属于待补件
        doc = _doc({"purpose": "采购原材料"},
                   parsing={"unresolved_required": ["purpose"], "fields": {}},
                   verifications=[_vrec(1, "purpose", "absent_in_source")])
        got = self._run(lambda d: d.get("purpose"), [doc])
        self.assertIn("已声明原件不存在", got.why)
        self.assertIn("待补件", got.why)
        self.assertNotIn("尚未核实", got.why)
        self.assertIn("无需补件", got.suggestion or "")

        # (3) 两者同时存在 → 并列且可区分
        d1 = _doc({"purpose": "采购原材料"}, parsing={"unresolved_fields": ["purpose"], "fields": {}},
                  doc_code="DD-A")
        d2 = _doc({"purpose": "采购原材料"},
                  parsing={"unresolved_required": ["purpose"], "fields": {}}, doc_code="DD-B",
                  verifications=[_vrec(2, "purpose", "masked_in_source")])

        class _ProbeAll(_Probe):
            def evaluate(self, docs):
                values = [doc.get("purpose") for doc in docs.all("DRAWDOWN_INSTRUCTION")]
                return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                                  why=f"读到 {values!r}")

        probe = _ProbeAll(lambda d: None)
        RULES.append(probe)
        try:
            results = run_all([d1, d2])
        finally:
            RULES.remove(probe)
        got = next(r for r in results if r.rule_id == _Probe.id)
        self.assertIn("尚未核实", got.why)
        self.assertIn("已声明原件不存在", got.why)
        self.assertIn("DD-A", got.why)
        self.assertIn("DD-B", got.why)

    # 附：整批单据都无解析回执 → 仍只给 PARSING_READY（门禁第 4 条）
    def test_whole_batch_without_receipt_yields_only_parsing_ready(self):
        marker = {"document_errors": ["NO_SERVER_PARSING_RECEIPT"], "fields": {}}
        docs = [_doc({"purpose": "x"}, parsing=dict(marker), doc_code="DD-1"),
                _doc({"purpose": "y"}, parsing=dict(marker), doc_code="DD-2")]
        probe = _Probe(lambda d: d.get("purpose"))
        RULES.append(probe)
        try:
            results = run_all(docs)
        finally:
            RULES.remove(probe)
        self.assertEqual([r.rule_id for r in results], ["PARSING_READY"])
        self.assertEqual(results[0].status, Status.WARN)
        self.assertIn("DD-1", results[0].why)
        self.assertIn("DD-2", results[0].why)


if __name__ == "__main__":
    unittest.main()
