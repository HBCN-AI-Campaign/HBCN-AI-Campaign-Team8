"""守卫：规则引用的字段键必须存在于"解析侧实际产出的键"。

背景（2026-10-25）：`DRAWDOWN_VS_FACILITY_LETTER__BRANCH` 读的是 `dd.get("branch")`，
而提款指令的键是 `lender_branch` → **恒为空串，规则永远比不了**；今天它显示 not_applicable
只是被 FOL 侧未核实掩盖。这类"两边各自自洽、合起来为零"的缺口要靠守卫拦住。

本测试做两件事：
1. **动态**：用"每个单据类型都带上全部 schema 字段"的合成 bundle 跑一遍全部规则，
   记录每条规则实际读过的键，凡不在该类型键集合里的都要报出来；
2. **静态**：扫 `locate()/_field_row()` 里的字面键，同样校验。

键集合 = 解析侧 schema（`parsing.registry.FIELDS`）∪ 已观测到的**派生键**（由 facility/records
层产出、不在 schema 里）。**尚未修**的键列在 `KNOWN_PENDING_DEAD_KEYS`：清单本测试会强制与实测
一致——**新冒出未登记的死键 → 失败**；**修好一个却没从清单删 → 也失败**。
"""
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.parsing.registry import FIELDS
from app.rule_engine import runner as R
from app.rule_engine.base import DocBundle, RULES, Status

# 解析侧实际产出的键 = schema 键 ∪ 下面这些派生键（不在 registry 里，但真回执里有）
DERIVED_KEYS = {
    "FACILITY_LETTER": {"facility_terms", "borrowers", "facility_limits", "borrower_allocations"},
}

# 已发现、**尚未修**的死键（全部经核实：全仓除 rules.py 外无任何产出方）。
# 每条都得给出路；修好后请从本清单删除，测试会强制。
KNOWN_PENDING_DEAD_KEYS = {
    ("FACILITY_LETTER", "facility_currency"),        # 额度计价币种：FOL 无此键（应从授信条款/关联上下文取）
    ("FACILITY_LETTER", "disbursement_threshold"),   # 受托支付阈值：schema 缺该字段（明细 Row39 需要）
    ("FACILITY_LETTER", "interest_period"),          # 利息期：FOL 无此键（逐段条款里）
    ("FACILITY_LETTER", "interest_rate"),            # 利率：同上
    ("FACILITY_LETTER", "latest_date"),              # FOL 最新日期：schema 缺该字段（此前台账已记"缺最新日期"）
    ("WAYBILL", "amount"),                           # 运单金额：运单 schema 无金额字段（明细金额链需要）
    # 支付方式（SUPPORTING__PAYMENT_METHOD）：2026-10-27 已把 `payment_method` 改为规范 key
    # `payment_terms`（企业版 T13 同读 payment_terms），故从本清单移除。**残留缺口**：
    # COMMERCIAL_ORDER 的 `payment_terms` 注册表尚未登记（工作簿列了「支付方式」，需解析线补注册）；
    # 因规则用 `ct.get(...) or po.get(...)` 短路，合成 bundle 里合同有值时不会读到订单键，
    # 故本守卫当前观测不到——登记在此备忘，待订单注册后按实测再并入。
    ("COMMERCIAL_CONTRACT", "validity_seal_signature"),  # 盖章签字有效性：schema 缺该字段
    ("COMMERCIAL_ORDER", "validity_seal_signature"),     # 同上
    ("PROFORMA_INVOICE", "validity_seal_signature"),     # 同上
}

_DUMMY = {"date": "2026-01-01", "money": "100", "currency_code": "USD", "decimal": "10",
          "account": "012345678901", "list": [], "json": [], "rows": [], "unit": "MT",
          "choice": "银行受托支付"}


def _keys_of(type_code: str) -> set[str]:
    return {s["key"] for s in FIELDS[type_code]} | DERIVED_KEYS.get(type_code, set())


def _synthetic_docs():
    docs = []
    for idx, (type_code, specs) in enumerate(FIELDS.items()):
        docs.append(SimpleNamespace(
            id=idx, doc_code=f"{type_code}-1", type_code=type_code, field_sources={},
            fields={s["key"]: _DUMMY.get(s.get("data_type") or "text", "文本") for s in specs},
        ))
    return docs


class RuleFieldKeyTests(unittest.TestCase):
    def test_rule_field_keys_exist_in_parsing_schema(self):
        documents = _synthetic_docs()
        trackers = {i: R._DocTracker(d.doc_code, set()) for i, d in enumerate(documents)}
        bundle = R.build_bundle(documents, trackers)
        type_of = {i: d.type_code for i, d in enumerate(documents)}

        found: set[tuple[str, str]] = set()
        for rule in RULES:
            for tracker in trackers.values():
                tracker.reset()
            rule.evaluate(bundle)
            for i, tracker in enumerate(trackers.values()):
                for key in tracker.seen:
                    if str(key).startswith("_"):
                        continue
                    if key not in _keys_of(type_of[i]):
                        found.add((type_of[i], key))

        # 静态：locate()/_field_row() 里的字面键
        source = Path(R.__file__).with_name("rules.py").read_text(encoding="utf-8")
        pattern = re.compile(r'(?:locate|_field_row)\(\s*(?:docs\s*,\s*)?"([A-Z_]+)"\s*,\s*"([a-z_]+)"')
        for match in pattern.finditer(source):
            type_code, key = match.group(1), match.group(2)
            if key not in _keys_of(type_code):
                found.add((type_code, key))

        unknown = found - KNOWN_PENDING_DEAD_KEYS
        self.assertEqual(
            unknown, set(),
            "规则引用了解析侧不产出的字段键（新增死键）——要么改对键名，要么登记进 "
            f"KNOWN_PENDING_DEAD_KEYS：{sorted(unknown)}",
        )
        fixed = KNOWN_PENDING_DEAD_KEYS - found
        self.assertEqual(
            fixed, set(),
            f"这些键已不再被引用（多半已修好），请从 KNOWN_PENDING_DEAD_KEYS 删除：{sorted(fixed)}",
        )

    def test_branch_rule_reads_lender_branch(self):
        """定死这次的修复：提款分行必须读 `lender_branch`（原来读 `branch` 恒为空）。"""
        source = Path(R.__file__).with_name("rules.py").read_text(encoding="utf-8")
        self.assertIn('dd.get("lender_branch")', source)
        self.assertNotIn('dd.get("branch")', source)

    def test_missing_branch_and_facility_purpose_are_not_reported_as_pass(self):
        docs = DocBundle(by_type={
            "DRAWDOWN_INSTRUCTION": [{"purpose": "采购钢材"}],
            "FACILITY_LETTER": [{"lender_branch": "上海分行"}],
        })
        by_id = {rule.id: rule for rule in RULES}
        branch = by_id["DRAWDOWN_VS_FACILITY_LETTER__BRANCH"].evaluate(docs)
        purpose = by_id["DRAWDOWN_VS_FACILITY_LETTER__PURPOSE"].evaluate(docs)
        self.assertEqual(branch.status, Status.WARN)
        self.assertEqual(purpose.status, Status.WARN)


if __name__ == "__main__":
    unittest.main()
