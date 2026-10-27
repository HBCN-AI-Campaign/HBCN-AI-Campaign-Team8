"""Rebuild the E87 source-logic correction from its preserved workbook wording.

Run from any directory: python code/backend/scripts/refresh_payment_method_source.py
The original workbook cells, notes, mapping ownership and rule counts stay intact.
The repository has no original checklist/mapping generator; this narrow refresh
is repeatable after regenerating either JSON artifact from the source workbook.
"""
import json
from pathlib import Path


PAYMENT_METHOD_LOGIC = (
    "if COMMERCIAL_CONTRACT.payment_method is not null or COMMERCIAL_ORDER.payment_method is not null: "
    "check payment_method is a compliant payment mechanism, e.g. 转账 / TT / 现金等合规方式 "
    "(examples, not a closed enumeration). "
    "payment_terms != payment_method: O/A、赊销、账期或到期日安排不能自动替代原件明确的payment_method触发事实；"
    "不能仅因不属于示例而判不合规，也不能仅凭账期推定支付方式合规；按原件实际支付方式和合规依据初判。"
)


def refresh(root):
    catalog_path = root / "database/material/checklist_rules.json"
    mapping_path = root / "docs/integration/第八套规则到网站finding映射-20261026.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    rule = next(rule for rule in catalog["rules"] if rule["id"] == "SUPPORTING__PAYMENT_METHOD")
    row = next(row for row in mapping["mapping"]
               if row["business_group_id"] == rule["id"] and row["source_row"] == 87)
    if "等合规方式" not in row["source_cells"]["E"] or "等合规方式" not in rule["sub_rules"][0]["note"]:
        raise ValueError("E87 source wording changed; review it before refreshing logic")
    rule["sub_rules"][0]["logic"] = PAYMENT_METHOD_LOGIC
    row["source_logic"] = PAYMENT_METHOD_LOGIC
    for path, data in ((catalog_path, catalog), (mapping_path, mapping)):
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    refresh(Path(__file__).resolve().parents[3])
