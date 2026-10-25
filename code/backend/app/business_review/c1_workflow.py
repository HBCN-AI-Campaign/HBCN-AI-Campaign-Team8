"""Bounded production adapter: only explicit semantic nodes with source evidence."""
import json

from ..config import settings
from .c1 import C1Client, Question, VERSION, decide
from .completion_gate import blocking_reason
from ..rule_engine.runner import _field_state, _verification_latest
from .verifications import effective_rule_projection


# Do not route numeric/identifier/date, external checks or disputed business policy.
SOFT_NODES = {
    "DRAWDOWN_VS_FACILITY_LETTER__FACILITY": (
        {"DRAWDOWN_INSTRUCTION": "facility", "FACILITY_LETTER": "facility"},
        "提款指令拟使用的授信内容与授信函的授信内容含义一致。"),
    "SUPPORTING__GOODS_OR_SERVICE": (
        {"COMMERCIAL_CONTRACT": "goods_or_service", "COMMERCIAL_ORDER": "goods_or_service",
         "PROFORMA_INVOICE": "goods_or_service", "WAYBILL": "goods_or_service",
         "CUSTOMS_DECLARATION": "goods_or_service"},
        "仅按明细规则第53行核对：所列贸易单据商品及关键规格相互一致，或合同涵盖订单、订单涵盖发票，发票与运单、报关单一致。中英文和详略差异本身不是不一致；不能忽略规格矛盾，不能以缺少说明推定相同。证据不足回答unknown。本项不判定提款用途是否涵盖商品。"),
    "SUPPORTING__PURPOSE_COVERAGE": (
        {"COMMERCIAL_CONTRACT": "goods_or_service", "COMMERCIAL_ORDER": "goods_or_service",
         "PROFORMA_INVOICE": "goods_or_service", "WAYBILL": "goods_or_service",
         "CUSTOMS_DECLARATION": "goods_or_service", "DRAWDOWN_INSTRUCTION": "purpose"},
        "仅按明细规则第57行核对：提款指令填写的概括贷款用途涵盖所列实际商品。不能以贸易单据商品相互一致代替用途覆盖核实，证据不足回答unknown。"),
}


def node_type(rule_id):
    return "semantic" if rule_id in SOFT_NODES else "deterministic_or_external"


def run_c1(task, findings, valid_location):
    skipped = []

    def skip(finding, code, reason, **details):
        skipped.append({"finding_id": finding.get("finding_id", finding["rule_id"]),
                        "rule_id": finding["rule_id"], "code": code, "reason": reason, **details})

    if not findings:
        skipped.append({"code": "no_findings", "reason": "本轮无规则结果，未调用C1"})
    if not settings.BUSINESS_REVIEW_C1_ENABLED:
        for finding in findings:
            skip(finding, "disabled", "C1开关关闭，本轮未调用模型")
        return {"status": "not_configured", "threshold": .9, "version": VERSION,
                "runs": [], "skipped": skipped, "calls": []}
    client, runs = None, []
    verification = _verification_latest(task.documents)
    emitted = {finding["rule_id"] for finding in findings}
    for rule_id in SOFT_NODES.keys() - emitted:
        skip({"rule_id": rule_id}, "node_not_emitted", "本轮规则未产生该语义节点，未调用模型")
    try:
        for finding in findings:
            spec = SOFT_NODES.get(finding["rule_id"])
            # A hard FAIL stays fixed. Only unresolved semantic WARN can be replaced.
            if not spec:
                skip(finding, "not_semantic_node", "不属于已授权的C1语义节点，保留原规则/专项结论")
                continue
            blocker = blocking_reason(finding)
            if blocker:
                skip(finding, "completion_blocked", blocker)
                continue
            if finding["raw_status"] != "warn":
                skip(finding, "raw_status_not_warn", "原规则为通过、不适用或硬失败，未进入C1",
                     raw_status=finding["raw_status"])
                continue
            keys, proposition = spec
            evidence, gaps = [], []
            for index, doc in enumerate(task.documents):
                type_code = getattr(doc.type_code, "value", doc.type_code)
                key = keys.get(type_code)
                if not key:
                    continue
                value = (doc.fields or {}).get(key)
                source = (doc.field_sources or {}).get(key)
                reasons = []
                if value in (None, "", [], {}):
                    reasons.append("missing_value")
                if not valid_location(source):
                    reasons.append("invalid_location")
                _, no_pass = _field_state(doc.fields or {}, verification.get(index, {}))
                if key in no_pass:
                    reasons.append("unverified_field")
                projections = effective_rule_projection(doc)
                projection = projections.get(key) if isinstance(projections, dict) else None
                if isinstance(projection, dict) and (projection.get("status") in {"missing", "conflict"}
                        or projection.get("value") != value):
                    reasons.append("unusable_projection")
                quality = next((f for f in findings if f.get("finding_id") == f"OCR_QUALITY__{doc.doc_code}__{key}"[:96]), None)
                if quality:
                    reasons.append("parse_quality_pending")
                if reasons:
                    gaps.append({"doc_code": doc.doc_code, "field_key": key, "codes": reasons})
                    continue
                evidence.append({"doc_code": doc.doc_code, "type_code": type_code,
                                 "field_key": key, "value": value, "source": source})
            required_types = ({"DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"}
                              if finding["rule_id"].endswith("__FACILITY") else
                              {"DRAWDOWN_INSTRUCTION"} if finding["rule_id"] == "SUPPORTING__PURPOSE_COVERAGE" else set())
            if gaps or len(evidence) < 2 or not required_types.issubset({e["type_code"] for e in evidence}) or (finding["rule_id"].endswith("__FACILITY") and
                    {e["type_code"] for e in evidence} != {"DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"}):
                skip(finding, "evidence_incomplete", "缺少完整可信字段及定位，保留待复核",
                     gaps=gaps, evidence_count=len(evidence))
                continue
            if client is None:
                client = C1Client(settings.BUSINESS_REVIEW_JEV_BASE_URL,
                                  settings.BUSINESS_REVIEW_JEV_API_KEY.get_secret_value(),
                                  settings.BUSINESS_REVIEW_LLM_BASE_URL,
                                  settings.BUSINESS_REVIEW_LLM_API_KEY.get_secret_value(),
                                  timeout=settings.BUSINESS_REVIEW_C1_TIMEOUT)
            question = Question(finding["rule_id"], proposition)
            output = decide(json.dumps(evidence, ensure_ascii=False), [question], client)
            row = output["items"][question.id]
            finding["c1"] = output
            finding["tier"] = "semantic_c1"
            # Evidence links stay attached to the current task/run, never generated by LLM.
            finding["c1_evidence"] = evidence
            finding["why"] = row["reason"] + "；仅为本项语义判定，最终贷款结论由审核人提交。"
            if row["value"] is not None:
                finding["status"] = "pass" if row["value"] else "fail"
                finding["requires_resolution"] = not row["value"]
            runs.append(output)
        items = [item for run in runs for item in run["items"].values()]
        decided = sum(item["value"] is not None for item in items)
        status = ("no_eligible_nodes" if not items else "awaiting_review" if not decided
                  else "partial" if decided < len(items) else "completed")
        return {"status": status, "version": VERSION, "executed_nodes": len(items),
                "decided_nodes": decided, "unknown_nodes": len(items) - decided,
                "threshold": .9, "runs": runs, "skipped": skipped, "calls": client.calls if client else []}
    finally:
        if client:
            client.close()
