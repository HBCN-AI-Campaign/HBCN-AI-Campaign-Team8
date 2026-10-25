"""Offline audit of the shared workbook field labels against the rule catalog.

Usage: python scripts/check_rule_field_coverage.py <05开发过程材料 directory>
It never calls OCR, models, databases, or the application server.
"""
import re
import sys
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.parsing.rule_fields import rule_field_catalog


TYPE_BY_NAME = {
    "授信使用申请书（提款指令）": "DRAWDOWN_INSTRUCTION",
    "贷款合同/授信函（FOL）": "FACILITY_LETTER",
    "支付指令（境外汇款申请书）": "PAYMENT_INSTRUCTION",
    "商业合同": "COMMERCIAL_CONTRACT", "商业订单": "COMMERCIAL_ORDER",
    "运单": "WAYBILL", "报关单": "CUSTOMS_DECLARATION", "形式发票": "PROFORMA_INVOICE",
}


def compact(value):
    return re.sub(r"[\s_\-/:：()（）]+", "", str(value or "").strip().lower())


def main(root):
    workbook = next(Path(root).glob("贷款文件比对要求*.xlsx"))
    sheet = openpyxl.load_workbook(workbook, read_only=True, data_only=True).worksheets[0]
    catalog = rule_field_catalog()
    unmatched = []
    matched = 0
    for row in list(sheet.iter_rows(values_only=True))[1:]:
        if not row[1] or not row[2]:
            continue
        type_code = TYPE_BY_NAME.get(str(row[1]).strip())
        label = str(row[2]).strip()
        target = str(row[3]).strip() if len(row) > 3 and row[3] else ""
        if not type_code:
            continue
        aliases = {
            compact(alias)
            for item in catalog.get(type_code, [])
            for alias in [item["rule_field"], *item["aliases"]]
        }
        if compact(label) in aliases or (target and compact(target) in aliases):
            matched += 1
        elif label != "订单号":
            unmatched.append((type_code, label, target))
    print({"matched": matched, "unmatched": len(unmatched), "catalog_entries": sum(map(len, catalog.values()))})
    for item in unmatched:
        print("UNMATCHED", item)
    return 1 if unmatched else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python scripts/check_rule_field_coverage.py <05开发过程材料>")
    raise SystemExit(main(sys.argv[1]))

