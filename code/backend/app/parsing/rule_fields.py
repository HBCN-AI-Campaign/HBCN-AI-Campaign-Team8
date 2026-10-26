"""Project parser fields into the versioned rule-field contract.

The projection is deliberately non-blocking: unresolved source fields remain visible
with a status and reason, while unrelated rules can continue to run.
"""
from __future__ import annotations

import re
from copy import deepcopy

from .registry import FIELDS
try:
    from .current import current_parsing
except ModuleNotFoundError as exc:
    if exc.name != __package__ + '.current':
        raise
    # Older isolated parser branches predate current.py; keep the same
    # precedence without replacing the integration line's shared helper.
    def current_parsing(fields):
        fields = fields or {}
        current = fields.get('_parsing_current')
        return current if isinstance(current, dict) else fields.get('_parsing') or {}

RULE_FIELD_SCHEMA_VERSION = "rule-fields/1.0"

# Spec (2026-10-26 §字段落表) fixes the verification vocabulary; the legacy parser used
# ``accepted``/``confirmed``/``provisional``. The projection reports the spec state while the
# legacy ``status`` key stays as it was, so existing consumers keep working.
_VERIFICATION_STATES = {
    "accepted": "verified", "confirmed": "verified", "verified": "verified",
    "needs_review": "needs_review", "provisional": "needs_review",
    "conflict": "conflict", "missing": "missing", "unreadable": "unreadable",
}


def _verification_status(status) -> str:
    return _VERIFICATION_STATES.get(str(status or ""), "needs_review")

# Seeded from the three shared field/rule workbooks. These are business labels,
# not model instructions; the canonical parser keys remain the stable interface.
WORKBOOK_ALIASES = {
    "DRAWDOWN_INSTRUCTION": {
        "lender_branch": ["分支行"], "facility_letter_date": ["授信函日期"],
        "drawdown_date": ["提款日", "拟授信使用日（提款日）"], "tranche": ["授信段"],
        "facility": ["授信"], "currency": ["提款币种"], "amount": ["提款金额"],
        "purpose": ["贷款用途", "提款用途"], "payment_account": ["支付账号", "贷款支付账号"],
        "disbursement_method": ["支付方式"],
    },
    "FACILITY_LETTER": {
        "date": ["授信函订立日期"], "lender_branch": ["贷款人", "贷款人（分支行）"],
        "facility_amount": ["授信金额"], "purpose": ["资金用途范围", "贷款用途"],
    },
    "PAYMENT_INSTRUCTION": {
        "currency": ["汇款币种"], "amount": ["付款金额"], "amount_in_words": ["大写金额"],
        "payment_account": ["支付账号"], "remitter_name": ["汇款人名称"],
        "purpose": ["汇款附言"], "payment_date": ["付款日期"],
    },
    "COMMERCIAL_CONTRACT": {
        "contract_no": ["合同号码"], "goods_or_service": ["采购/服务标的", "商品描述"],
        "seller": ["销售方", "卖方", "服务提供方"], "buyer": ["收货方", "买方", "服务接收方"],
        "amount": ["合同总金额"],
    },
    "PROFORMA_INVOICE": {
        "invoice_no": ["发票号码"], "contract_no": ["合同号码"],
        "goods_or_service": ["采购/服务标的"], "amount": ["发票总金额"],
    },
    "WAYBILL": {
        "bill_of_lading_no": ["提单号"], "goods_or_service": ["采购/服务标的"],
        "country_of_departure": ["启运国"],
    },
    "CUSTOMS_DECLARATION": {
        "contract_no": ["合同协议号"], "bill_of_lading_no": ["提单号"],
        "goods_or_service": ["商品名称"], "country_of_departure": ["启运国"],
    },
}

# Additional workbook labels are kept in the directory even when the current
# parser has no source spec yet; those entries become explicit ``missing`` facts.
WORKBOOK_ALIASES["DRAWDOWN_INSTRUCTION"].update({
    "lender_branch": ["分支行", "分支行/支行"], "interest_period": ["利息期"],
    "interest_rate": ["利率", "贷款利率"], "maturity_date": ["到期日", "贷款到期日"],
    "commitment": ["承诺内容"], "disbursement_method": ["支付方式", "贷款支付方式"],
})
WORKBOOK_ALIASES["FACILITY_LETTER"].update({
    "latest_date": ["最新日期"], "facility": ["授信段内容", "授信内容"],
    "allowed_currencies": ["币种", "允许币种"], "interest_period": ["利息期"],
    "interest_rate": ["利率"], "maturity_date": ["到期日期"],
    "disbursement_method": ["是否银行受托支付"], "commitment": ["承诺内容"],
})
WORKBOOK_ALIASES["PAYMENT_INSTRUCTION"].update({
    "amount_in_words": ["大写金额", "金额大写"], "payee_account": ["收款账号", "收款人账号"],
    "payee": ["收款人", "收款人名称"], "payee_bank_country": ["收款国家", "贷款去向"],
    "application_date": ["申请日期"], "debit_date": ["扣款日期"],
    "transaction_remark": ["交易附言"],
})
for _type in ("COMMERCIAL_CONTRACT", "COMMERCIAL_ORDER", "PROFORMA_INVOICE"):
    WORKBOOK_ALIASES.setdefault(_type, {}).update({
        "order_no": ["订单号", "对应订单号"], "contract_no": ["合同号码", "对应合同号码", "对应合同号"],
        "date": ["合同日期", "订单日期", "发票日期", "日期&账期"],
        "goods_or_service": ["采购/服务标的", "货物标的", "商品名称"],
        "seller": ["销售方", "卖方", "服务提供方", "发货方"],
        "buyer": ["收货方", "买方", "服务接收方"], "amount": ["合同总金额", "订单金额", "发票总金额", "总价", "金额"],
        "quantity": ["货物数量", "数量及单位"], "unit_price": ["货物单价", "单价"],
        "payee_bank_country": ["收款国家", "贷款去向"], "payment_terms": ["支付条款"],
        "effective_terms": ["有效性", "生效条款"], "payee_account": ["收款账号信息", "收款账号信息（户名/账号/银行）"],
        "disbursement_method": ["支付方式"],
    })
WORKBOOK_ALIASES["COMMERCIAL_CONTRACT"].update({
    "seller": ["销售方/卖方/服务提供方"], "buyer": ["收货方/买方/服务接收方"],
})
WORKBOOK_ALIASES["COMMERCIAL_ORDER"].update({
    "seller": ["销售方/卖方"], "buyer": ["收货方/买方"], "payee_account": ["收款账号信息"],
})
WORKBOOK_ALIASES["PROFORMA_INVOICE"].update({
    "seller": ["销售方/卖方"], "buyer": ["收货方/买方"],
})
WORKBOOK_ALIASES["WAYBILL"].update({
    "contract_no": ["对应合同号", "合同号码"], "order_no": ["对应订单号", "订单号"],
    "goods_or_service": ["采购/服务标的", "货物标的"], "shipment_date": ["运输日期", "日期&账期"],
    "seller": ["发货方", "销售方/卖方/服务提供方"], "buyer": ["收货方", "收货方/买方/服务接收方"],
    "destination": ["目的地", "贷款去向"], "amount": ["货值金额", "金额"], "quantity": ["货物数量"],
})
WORKBOOK_ALIASES["CUSTOMS_DECLARATION"].update({
    "order_no": ["订单号"], "date": ["报关日期", "日期&账期"],
    "goods_or_service": ["采购/服务标的", "货物标的", "商品名称"],
    "buyer": ["境内收发货人", "收货方/买方/服务接收方"],
    "destination": ["目的地"], "amount": ["申报金额", "总价", "金额"], "quantity": ["货物数量", "数量及单位"],
    "unit_price": ["货物单价", "单价"],
})

WORKBOOK_EXTRA_FIELDS = {
    "DRAWDOWN_INSTRUCTION": [("commitment", "承诺内容", "text")],
    "FACILITY_LETTER": [("latest_date", "最新日期", "date"), ("maturity_date", "到期日期", "date"),
                         ("interest_period", "利息期", "text"), ("interest_rate", "利率", "text"),
                         ("disbursement_method", "是否银行受托支付", "text"), ("commitment", "承诺内容", "text")],
    "PAYMENT_INSTRUCTION": [("application_date", "申请日期", "date"), ("debit_date", "扣款日期", "date"),
                             ("transaction_remark", "交易附言", "text")],
    "COMMERCIAL_CONTRACT": [("effective_terms", "生效条款", "text"), ("disbursement_method", "支付方式", "text")],
    "COMMERCIAL_ORDER": [("effective_terms", "生效条款", "text"), ("payee_account", "收款账号信息", "account"),
                          ("payee_bank_country", "收款国家", "text"), ("disbursement_method", "支付方式", "text")],
    "WAYBILL": [("amount", "货值金额", "money")],
    "PROFORMA_INVOICE": [("effective_terms", "生效条款", "text")],
}


# Machine-side facts that travel with a field whenever they exist: a suggestion, its origin and
# verification state, the explanation and the evidence. They must survive even when there is no
# working value, otherwise a real candidate would be invisible downstream.
PROJECTED_MACHINE_KEYS = ('suggested_value', 'effective_value', 'value_origin', 'verification_status',
                          'verification_issues', 'confidence', 'confidence_source', 'reason', 'reminder',
                          'evidence_refs', 'location_status', 'candidates')


def _norm(value) -> str:
    return re.sub(r"[\s_\-/:：]+", "", str(value or "").strip().lower())


def _catalog(type_code: str) -> list[dict]:
    result = []
    for spec in FIELDS.get(type_code, []):
        aliases = [spec.get("label", ""), *spec.get("aliases", []),
                   *WORKBOOK_ALIASES.get(type_code, {}).get(spec["key"], [])]
        result.append({
            "rule_field": spec["key"],
            "source_fields": [spec["key"]],
            "aliases": aliases,
            "data_type": spec.get("data_type", "text"),
            "required": bool(spec.get("required")),
            "extraction_spec_available": True,
        })
    known = {item["rule_field"] for item in result}
    for key, label, data_type in WORKBOOK_EXTRA_FIELDS.get(type_code, []):
        if key in known:
            continue
        result.append({
            "rule_field": key,
            "source_fields": [key],
            "aliases": [label, *WORKBOOK_ALIASES.get(type_code, {}).get(key, [])],
            "data_type": data_type,
            "required": False,
            "extraction_spec_available": False,
        })
    return result


def rule_field_catalog(type_code: str | None = None) -> dict | list[dict]:
    """Return the versioned catalog for admin display and seed/export scripts."""
    if type_code is not None:
        return deepcopy(_catalog(type_code))
    return {code: deepcopy(_catalog(code)) for code in FIELDS}


def project_rule_fields(type_code: str, fields: dict) -> dict:
    """Build a server-owned rule projection without rejecting the whole document."""
    raw = {key: value for key, value in (fields or {}).items() if not str(key).startswith("_")}
    parsing = current_parsing(fields)
    audit = parsing.get("fields") or {}
    projection = {}

    for definition in _catalog(type_code):
        target = definition["rule_field"]
        matches = []
        for source_key in definition["source_fields"]:
            if source_key in raw:
                matches.append((source_key, raw[source_key], "source_key"))
        # Compatibility for older/manual payloads where only the human label was kept.
        aliases = {_norm(item) for item in definition["aliases"] if item}
        for source_key, item in audit.items():
            machine = item.get("machine") if isinstance(item, dict) else None
            label = machine.get("label") if isinstance(machine, dict) else None
            if source_key in raw and (_norm(label) in aliases or _norm(source_key) == _norm(target)):
                if not any(existing[0] == source_key for existing in matches):
                    matches.append((source_key, raw[source_key], "alias"))

        entry = {
            "rule_field": target,
            "value": None,
            "raw_value": None,
            "status": "missing",
            "source_field_keys": [],
            "source": None,
            "mapping_method": "unresolved",
            "mapping_version": RULE_FIELD_SCHEMA_VERSION,
            "data_type": definition["data_type"],
            "required": definition["required"],
            "issues": ["RULE_FIELD_NOT_FOUND"],
        }
        if not definition['extraction_spec_available']:
            entry['issues'].append('RULE_FIELD_EXTRACTION_SPEC_MISSING')
        # A code/SDK/human decision for the canonical key is already the working
        # value. Historical aliases remain in the audit, not a second veto.
        canonical = (audit.get(target) or {}).get('machine') or {}
        if canonical.get('value_origin') in {'code', 'ai', 'human'} and target in raw:
            matches = [(target, raw[target], 'source_key')]
        if len(matches) > 1:
            entry["status"] = "conflict"
            entry["source_field_keys"] = [item[0] for item in matches]
            entry["issues"] = ["RULE_FIELD_MULTIPLE_SOURCES"]
        elif matches:
            source_key, value, method = matches[0]
            source_audit = audit.get(source_key) if isinstance(audit, dict) else None
            machine = source_audit.get("machine") if isinstance(source_audit, dict) else None
            source_status = (source_audit or {}).get("status") if isinstance(source_audit, dict) else None
            source = (source_audit or {}).get("source") if isinstance(source_audit, dict) else None
            if source is None and isinstance(machine, dict):
                source = machine.get("source")
            entry.update(
                value=deepcopy(value),
                raw_value=(machine or {}).get("raw_value") if isinstance(machine, dict) else value,
                status=("accepted" if source_status in {"accepted", "confirmed"} else source_status or "provisional"),
                source_field_keys=[source_key],
                source=deepcopy(source),
                mapping_method="deterministic_key" if method == "source_key" else "deterministic_alias",
                issues=list((source_audit or {}).get("issues") or []) if isinstance(source_audit, dict) else [],
            )
            if entry["value"] is None:
                # An empty value must not erase *why* it is empty: "conflicting candidates" and
                # "the original carries nothing" are different facts (consensus 2026-10-26 §二.1).
                if entry["status"] not in {"conflict", "unreadable"}:
                    entry["status"] = "missing"
                entry["issues"] = list(dict.fromkeys([*entry["issues"], "RULE_FIELD_EMPTY"]))
            for key in PROJECTED_MACHINE_KEYS:
                if isinstance(machine, dict) and key in machine:
                    entry[key] = deepcopy(machine[key])
        else:
            # No working value, but the field may still carry a suggestion, reason, reminder and
            # evidence; dropping them would hide a real candidate from every downstream reader.
            fallback = (audit.get(target) or {}).get('machine') if isinstance(audit, dict) else None
            if isinstance(fallback, dict):
                for key in PROJECTED_MACHINE_KEYS:
                    if key in fallback:
                        entry[key] = deepcopy(fallback[key])
                # A presentation candidate is not the same fact as "the original has nothing":
                # the spec keeps "not yet verified" separate from "missing".
                if (fallback.get('suggested_value') not in (None, '', [])
                        and not fallback.get('verification_status')):
                    entry['status'] = 'needs_review'
        # The working value must never be conflated with its origin or verification state: an
        # unresolved field still carries an explicit origin/state instead of a value. The key for a
        # suggestion always exists — ``null`` means "no candidate", which is not the same as
        # "not looked at", and ``value`` must never stand in for a suggestion.
        entry.setdefault('suggested_value', None)
        entry.setdefault('value_origin', 'unknown')
        entry['verification_status'] = _verification_status(
            entry.get('verification_status') or entry.get('status'))
        projection[target] = entry
    return projection

