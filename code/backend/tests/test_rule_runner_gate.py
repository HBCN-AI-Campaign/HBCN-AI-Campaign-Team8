"""规则执行器：字段读取追踪的回归（现行「照常算 + 如实标注」语义）。

**重要（2026-10-26 全链路 AI 自主初判共识）**：旧断言属「闸门语义」——曾要求
「取自未核实字段的规则降为 WARN（不得 PASS/FAIL）」、且整批无回执时只给 PARSING_READY。
该降级**是有意移除的**（`AGENTS.md` + `docs/integration/全链路AI自主初判共识-20261026.md`：
规则只做确定性计算，结果都进 C1；局部问题不得阻断其他项）。故本文件按现行语义更新：
  - 读了未核实字段的规则**照常产出原判**（PASS/FAIL），不再被降级为 WARN；
  - 未核实事实仍**可被追踪**（`_DocTracker.seen` 等），并随 C1 一并送交，只作提示不阻断；
  - 未核实/无回执只影响 `PARSING_READY` 这类**展示性 WARN**，不再阻断其他规则执行；
  - 字段访问追踪仍必须 fail-closed 记录（供守卫与诊断），但不再覆盖确定性结果。

保留的硬契约：`run_all` 路径内**不得产生任何 SQL**（关系未 eager-load 时只读已加载属性）。
"""
import unittest
from types import SimpleNamespace

from app.rule_engine import runner as R
from app.rule_engine.base import RULES, Rule, RuleResult, Status
from app.rule_engine.runner import run_all


class _Probe(Rule):
    """测试探针：按传入的读取方式读一个字段，恒返回 PASS，用于观察判定是否被改写。"""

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

    # 现行语义：直读未核实字段 → 判定照常（探针恒 PASS）
    def test_direct_get_of_unverified_field_keeps_original_verdict(self):
        doc = _doc({"purpose": "采购原材料"}, parsing={"unresolved_fields": ["purpose"], "fields": {}})
        result = self._run(lambda d: d.get("purpose"), [doc])
        self.assertEqual(result.status, Status.PASS)
        self.assertNotIn("未核验不得当作通过", result.why)
        self.assertFalse(result.automation_blocked)

    # 现行语义：批量读取路径也不再降级（但读取仍被记录，见 test_seen_is_still_tracked）
    def test_bulk_read_paths_keep_original_verdict(self):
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
                self.assertEqual(result.status, Status.PASS, f"{label} 路径被改写了判定")

    # 只读已核实字段 → 仍保持 PASS
    def test_reading_only_verified_fields_keeps_pass(self):
        doc = _doc({"currency": "USD", "purpose": "采购原材料"},
                   parsing={"unresolved_fields": ["purpose"], "fields": {"currency": {"final_value": "USD"}}})
        result = self._run(lambda d: d.get("currency"), [doc])
        self.assertEqual(result.status, Status.PASS, result.why)

    # 未核实字段值本身是 None → 判定照常，不降级
    def test_unverified_field_with_none_value_keeps_original_verdict(self):
        doc = _doc({"purpose": None}, parsing={"unresolved_fields": ["purpose"], "fields": {}})
        result = self._run(lambda d: d.get("purpose"), [doc])
        self.assertEqual(result.status, Status.PASS)
        self.assertNotIn("未核验不得当作通过", result.why)

    # 仅做"判空"不暴露字段值 → 保持 PASS
    def test_truthiness_check_alone_keeps_pass(self):
        doc = _doc({"currency": "USD", "purpose": "采购原材料"},
                   parsing={"unresolved_fields": ["purpose"], "fields": {"currency": {"final_value": "USD"}}})
        result = self._run(lambda d: bool(d) and d.get("currency"), [doc])
        self.assertEqual(result.status, Status.PASS, result.why)

    # 显式 len() 仍按"整份被触碰"记录，但不再据此降级
    def test_explicit_len_keeps_original_verdict(self):
        doc = _doc({"currency": "USD", "purpose": "采购原材料"},
                   parsing={"unresolved_fields": ["purpose"], "fields": {"currency": {"final_value": "USD"}}})
        result = self._run(lambda d: len(d) and d.get("currency"), [doc])
        self.assertEqual(result.status, Status.PASS)

    # 字段被经办人改过（与 final_value 不一致）也按未核实记录，但判定照常
    def test_edited_field_keeps_original_verdict(self):
        doc = _doc({"purpose": "经办人改过的值"},
                   parsing={"fields": {"purpose": {"final_value": "原件识别值"}}})
        result = self._run(lambda d: d.get("purpose"), [doc])
        self.assertEqual(result.status, Status.PASS)

    # 读取路径仍被 fail-closed 记录（`_DocTracker.seen`，供守卫/诊断）——未核实字段不得漏记
    def test_seen_is_still_tracked_for_unverified_field(self):
        doc = _doc({"purpose": "采购原材料"}, parsing={"unresolved_fields": ["purpose"], "fields": {}})
        trackers = {0: R._DocTracker(doc.doc_code, {"purpose"})}
        bundle = R.build_bundle([doc], trackers)
        bundle.first("DRAWDOWN_INSTRUCTION").get("purpose")
        self.assertIn("purpose", trackers[0].seen)

    # 终态 absent_in_source → 不再阻塞门禁（无 PARSING_READY），且消费它的规则照常判 PASS
    def test_absent_in_source_stops_blocking_and_does_not_force_warn(self):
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
        self.assertEqual(got.status, Status.PASS)

    # 说明：人工核实层（2026-10-25 已接线）——
    #   `confirmed`/`absent_in_source`/`masked_in_source` 解除阻塞；规则层只读已加载属性。

    # confirmed → 不再阻塞，且允许正常判 PASS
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

    # 同一字段多条核实记录 → 取 id 最大的一条为当前态（影响是否阻塞门禁，不降级判定）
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
        self.assertNotIn("PARSING_READY", [r.rule_id for r in results],
                         "id 最大的 absent_in_source 已解除阻塞")
        got = next(r for r in results if r.rule_id == _Probe.id)
        self.assertEqual(got.status, Status.PASS)

    # 契约（架构师 2026-10-25 硬要求）：run_all 路径内**不得产生任何 SQL**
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

        # 正对照：直接访问该属性确实会触发一次加载查询
        event.listen(engine, "before_cursor_execute", _count)
        try:
            _ = list(documents[0].field_verifications)
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        self.assertEqual(len(queries), 1, "正对照：直接访问应触发一次加载查询")
        db.close()
        engine.dispose()

    # 文案契约：PARSING_READY 描述**实际行为**（未核实只作提示，不再判为未核验）
    def test_parsing_ready_wording_matches_actual_behavior(self):
        # 字段无工作值且未核实 → 仍阻塞门禁，产出 PARSING_READY（有值被自动采用时不再列示）
        doc = _doc({}, parsing={"unresolved_required": ["purpose"], "fields": {}})
        results = run_all([doc])
        ready = next(r for r in results if r.rule_id == "PARSING_READY")
        self.assertEqual(ready.status, Status.WARN)
        self.assertIn("业务规则已照跑", ready.why)
        self.assertIn("不再据此把相关规则判为未核验", ready.why)

    # 旧降级实现已随共识移除：不再存在把判定改写成 WARN 的 `_unverified_result`
    def test_legacy_unverified_result_helper_is_removed(self):
        self.assertFalse(hasattr(R, "_unverified_result"))

    # 整批单据都无解析回执 → 仍给 PARSING_READY，但业务规则照跑（不再只给一条）
    def test_whole_batch_without_receipt_still_runs_all_rules(self):
        marker = {"document_errors": ["NO_SERVER_PARSING_RECEIPT"], "fields": {}}
        docs = [_doc({"purpose": "x"}, parsing=dict(marker), doc_code="DD-1"),
                _doc({"purpose": "y"}, parsing=dict(marker), doc_code="DD-2")]
        probe = _Probe(lambda d: d.get("purpose"))
        RULES.append(probe)
        try:
            results = run_all(docs)
        finally:
            RULES.remove(probe)
        rule_ids = [r.rule_id for r in results]
        self.assertIn("PARSING_READY", rule_ids)
        ready = next(r for r in results if r.rule_id == "PARSING_READY")
        self.assertEqual(ready.status, Status.WARN)
        self.assertIn("DD-1", ready.why)
        self.assertIn("DD-2", ready.why)
        self.assertGreater(len(results), 1, "无回执只作提示，其他规则仍须照跑")
        self.assertIn(_Probe.id, rule_ids)


def _facility_context(status="needs_review", reminder="授信关联尚未就绪（测试）：允许提款币种待核实。",
                      app_status="accepted", permitted_status="accepted", currencies=("USD", "EUR")):
    return {
        "status": status,
        "reminder": reminder,
        "term_application": {
            "status": app_status, "facility_name": "循环授信A",
            "facts": {"permitted_currencies": {
                "status": permitted_status, "value": {"currencies": list(currencies)}}},
        },
    }


def _currency_docs(dd_ccy="USD", context=None):
    from app.rule_engine.base import DocBundle
    return DocBundle(by_type={
        "FACILITY_LETTER": [{"_facility_context": context if context is not None else _facility_context()}],
        "DRAWDOWN_INSTRUCTION": [{"currency": dd_ccy, "tranche": "循环授信A"}],
    })


class FacilityStatusIsNotAGateTests(unittest.TestCase):
    """2026-10-26 共识：授信关联状态只影响展示/提醒，不再当闸门；不 ready 也照常计算。

    旧行为：`R_DrawdownCurrencyInFacilityScope` 在 `context.status != 'ready'` 时直接
    返回 WARN「尚未核实」，不继续算。现改为照常计算，并把未就绪事实写进 why。
    """

    def _rule(self):
        from app.rule_engine.rules import R_DrawdownCurrencyInFacilityScope
        return R_DrawdownCurrencyInFacilityScope()

    def test_rule_still_runs_and_passes_when_status_not_ready(self):
        got = self._rule().evaluate(_currency_docs("USD"))
        self.assertEqual(got.status, Status.PASS, "不 ready 不得阻断规则执行")
        self.assertIn("授信关联尚未就绪", got.why)

    def test_rule_still_fails_on_out_of_scope_when_status_not_ready(self):
        got = self._rule().evaluate(_currency_docs("JPY"))
        self.assertEqual(got.status, Status.FAIL, "超范围仍应如实判 fail，不被状态掩盖")
        self.assertIn("授信关联尚未就绪", got.why)

    def test_generic_reminder_when_context_has_no_reminder(self):
        got = self._rule().evaluate(_currency_docs("USD", context=_facility_context(reminder="")))
        self.assertEqual(got.status, Status.PASS)
        self.assertIn("授信关联尚未就绪", got.why)

    def test_ready_status_adds_no_note(self):
        got = self._rule().evaluate(_currency_docs("USD", context=_facility_context(status="ready", reminder="")))
        self.assertEqual(got.status, Status.PASS)
        self.assertNotIn("授信关联尚未就绪", got.why)


class RunAllPreloadContractTests(unittest.TestCase):
    """③ 三处 `run_all` 调用点必须自足预加载人工核实层，避免关系 unloaded 时静默读空。"""

    def _task(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from app import models
        from app.database import Base

        engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                               poolclass=StaticPool)
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        task = models.ReviewTask(task_code="T-P", borrower="测试企业", drawdown_currency="USD")
        db.add(task)
        db.flush()
        task.documents.append(models.Document(
            doc_code="DD-1", type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
            fields={"purpose": "x", "_parsing": {"unresolved_required": ["purpose"]}},
        ))
        db.commit()
        db.expire_all()  # 模拟主链 lock/commit 后关系被 expire → 未预加载即 unloaded
        return db, engine, task

    @staticmethod
    def _unloaded(doc) -> bool:
        from sqlalchemy import inspect
        return "field_verifications" in inspect(doc).unloaded

    def test_handoff_items_preloads_verifications(self):
        db, engine, task = self._task()
        try:
            from app.review_agent import _handoff_items
            self.assertTrue(self._unloaded(task.documents[0]), "前提：进调用点前应为 unloaded")
            _handoff_items(task)
            self.assertFalse(self._unloaded(task.documents[0]), "_handoff_items 应预加载核实层")
        finally:
            db.close()
            engine.dispose()

    def test_handoff_meta_preloads_verifications(self):
        db, engine, task = self._task()
        try:
            from app.routers.tasks import _handoff_meta
            self.assertTrue(self._unloaded(task.documents[0]), "前提：进调用点前应为 unloaded")
            _handoff_meta(task, "NO_SUCH_RULE")
            self.assertFalse(self._unloaded(task.documents[0]), "_handoff_meta 应预加载核实层")
        finally:
            db.close()
            engine.dispose()

    def test_run_rules_preloads_verifications(self):
        db, engine, task = self._task()
        try:
            from app.rule_orchestrator import run_rules
            self.assertTrue(self._unloaded(task.documents[0]), "前提：进调用点前应为 unloaded")
            results, source = run_rules(task, task.documents)
            self.assertEqual(source, "local")
            self.assertTrue(results)
            self.assertFalse(self._unloaded(task.documents[0]), "run_rules 本地路径应预加载核实层")
        finally:
            db.close()
            engine.dispose()


if __name__ == "__main__":
    unittest.main()