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


def _doc(fields, parsing=None, doc_code="DD-1"):
    data = dict(fields)
    if parsing is not None:
        data["_parsing"] = parsing
    return SimpleNamespace(id=1, doc_code=doc_code, type_code="DRAWDOWN_INSTRUCTION",
                           fields=data, field_sources={})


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

    # 说明：**人工核实层本晚未接线**，故本文件不含"终态解除阻断 / confirmed 可 PASS"
    # 一类用例——那些前提随该层的接线一起回来（届时由调用方以可选 kwargs 传入核实态）。
    # 相关用例见历史提交 e130cc8 与 %TEMP%\ruleid\runner.with-veriflayer.py。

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