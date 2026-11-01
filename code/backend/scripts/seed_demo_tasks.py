"""造演示任务数据脚本。

复制任务 2026-0004 的 7 份单据（含完整解析元数据），改关键字段值，
生成两个演示任务：
- 任务A (2026-0005)：语义等价演示（场景01币种折算 + 02中英文 + 03专业名词 + 04用途说法）
- 任务B (2026-0006)：违规用途演示（场景05）

用法：在 backend 目录下
  .venv/Scripts/python.exe scripts/seed_demo_tasks.py [--reset]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "loan_review.db"
SRC_TASK_ID = 4  # 以任务 2026-0004 为模板


def _set_field(fields: dict, key: str, value):
    """更新业务字段值，并同步 _auto_adoptions[key].working_value。"""
    fields[key] = value
    adoptions = fields.get("_auto_adoptions")
    if isinstance(adoptions, dict) and key in adoptions:
        if isinstance(adoptions[key], dict):
            adoptions[key]["working_value"] = value


def _set_task_request(fields: dict, currency: str, amount: str):
    """同步 _parsing.facility_context.task_request 的币种/金额。"""
    p = fields.get("_parsing")
    if not isinstance(p, dict):
        return
    fc = p.get("facility_context")
    if not isinstance(fc, dict):
        return
    tr = fc.get("task_request")
    if isinstance(tr, dict):
        tr["drawdown_currency"] = currency
        tr["drawdown_amount"] = amount


def build_documents(conn, kind: str) -> list[dict]:
    """基于任务4复制 7 份单据，按 kind 改字段，返回 documents 行数据。"""
    cur = conn.cursor()
    cur.execute(
        "SELECT doc_code, type_code, fields, pdf_file, field_sources "
        "FROM documents WHERE task_id=? ORDER BY id",
        (SRC_TASK_ID,),
    )
    docs = {}
    for doc_code, type_code, fields_json, pdf, sources_json in cur.fetchall():
        docs[type_code] = {
            "doc_code": doc_code,
            "type_code": type_code,
            "fields": json.loads(fields_json) if fields_json else {},
            "pdf_file": pdf,
            "field_sources": json.loads(sources_json) if sources_json else {},
        }

    def get(t):
        return deepcopy(docs[t])

    # 语义等价演示（任务A）的字段改造
    fol = get("FACILITY_LETTER")
    dd = get("DRAWDOWN_INSTRUCTION")
    pi = get("PAYMENT_INSTRUCTION")
    ct = get("COMMERCIAL_CONTRACT")
    pi2 = get("PROFORMA_INVOICE")
    cd = get("CUSTOMS_DECLARATION")
    wb = get("WAYBILL")

    if kind == "equivalent":
        # F1 FOL：真正语义等价的中英文（RMB Revolving Loan Facility ↔ 人民币循环贷款授信）
        _set_field(fol["fields"], "facility", "RMB Revolving Loan Facility")
        _set_field(fol["fields"], "purpose", "working capital")
        # F2 提款：币种 USD（触发折算）、真正等价中文授信、用途流动资金周转
        _set_field(dd["fields"], "facility", "人民币循环贷款授信")
        _set_field(dd["fields"], "tranche", "人民币循环贷款授信")
        _set_field(dd["fields"], "currency", "USD")
        _set_field(dd["fields"], "amount", 12000000.0)
        _set_field(dd["fields"], "purpose", "流动资金周转")
        _set_task_request(dd["fields"], "USD", "12000000.00")
        # PI-01 支付：币种 CNY、金额 = 1200万USD × 7.2 = 8640万
        _set_field(pi["fields"], "currency", "CNY")
        _set_field(pi["fields"], "amount", 86400000.0)
        _set_field(pi["fields"], "amount_in_words", "人民币捌仟陆佰肆拾万元整")
        # 贸易单据：同品牌同型号中英对照（CR POSMAC L5 COIL ↔ 浦项制铁 CR POSMAC L5 钢卷）
        _set_field(ct["fields"], "goods_or_service", "CR POSMAC L5 COIL")
        _set_field(pi2["fields"], "goods_or_service", "CR POSMAC L5 COIL")
        _set_field(cd["fields"], "goods_or_service", "浦项制铁 CR POSMAC L5 钢卷")
        _set_field(wb["fields"], "goods_or_service", "CR POSMAC L5 COIL")
        currency, amount = "USD", 12000000.0
    elif kind == "forbidden":
        # 任务B：仅把提款用途改为违规表述
        _set_field(dd["fields"], "purpose", "用于股东分红及偿还关联方拆借")
        currency, amount = "CNY", 12000000.0
    else:
        raise ValueError(f"unknown kind: {kind}")

    return [fol, dd, pi, ct, pi2, cd, wb], currency, amount


def seed(conn, kind: str, task_code: str):
    cur = conn.cursor()
    documents, currency, amount = build_documents(conn, kind)
    borrower = "ABC有限公司"

    # 插入任务
    now = datetime.now(timezone.utc).isoformat()
    cur.execute(
        "INSERT INTO review_tasks (task_code, customer_id, borrower, drawdown_currency, "
        "drawdown_amount, status, needs_recheck, submitted_by, created_at) "
        "VALUES (?, NULL, ?, ?, ?, 'PENDING', 0, 1, ?)",
        (task_code, borrower, currency, amount, now),
    )
    task_id = cur.lastrowid

    # 插入单据
    for d in documents:
        cur.execute(
            "INSERT INTO documents (task_id, doc_code, type_code, fields, pdf_file, field_sources) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                task_id,
                d["doc_code"],
                d["type_code"],
                json.dumps(d["fields"], ensure_ascii=False),
                d["pdf_file"],
                json.dumps(d["field_sources"], ensure_ascii=False),
            ),
        )
    conn.commit()
    print(f"[OK] 任务 {task_code} (id={task_id}) 已创建，7 份单据，币种={currency} 金额={amount}")
    return task_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="先删除已存在的演示任务再重建")
    args = ap.parse_args()

    conn = sqlite3.connect(DB)
    cur = conn.cursor()

    if args.reset:
        cur.execute("DELETE FROM documents WHERE task_id IN (SELECT id FROM review_tasks WHERE task_code IN ('2026-0005','2026-0006'))")
        cur.execute("DELETE FROM check_results WHERE task_id IN (SELECT id FROM review_tasks WHERE task_code IN ('2026-0005','2026-0006'))")
        cur.execute("DELETE FROM review_tasks WHERE task_code IN ('2026-0005','2026-0006')")
        conn.commit()
        print("[OK] 已清除旧的演示任务 2026-0005 / 2026-0006")

    # 已存在则跳过
    cur.execute("SELECT COUNT(*) FROM review_tasks WHERE task_code='2026-0005'")
    if cur.fetchone()[0] == 0:
        seed(conn, "equivalent", "2026-0005")
    else:
        print("[SKIP] 2026-0005 已存在")

    cur.execute("SELECT COUNT(*) FROM review_tasks WHERE task_code='2026-0006'")
    if cur.fetchone()[0] == 0:
        seed(conn, "forbidden", "2026-0006")
    else:
        print("[SKIP] 2026-0006 已存在")

    conn.close()


if __name__ == "__main__":
    main()
