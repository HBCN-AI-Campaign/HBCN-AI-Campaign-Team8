"""All-rule C1 orchestration; optional source-specific propositions are context only."""
import json

from ..config import settings
from .c1 import C1Client, Question, VERSION, decide
from .completion_gate import blocking_reason
from ..rule_engine.runner import _field_state, _verification_latest
from .verifications import effective_rule_projection, field_decisions
from ..parsing.current import current_parsing
from .c1_evidence import candidate_details, facility_scopes


# Optional detailed source definitions; every business rule is routed regardless of this map.
RULE_PROPOSITIONS = {
    "DRAWDOWN_VS_FACILITY_LETTER__FACILITY": (
        {"DRAWDOWN_INSTRUCTION": "facility", "FACILITY_LETTER": "facility"},
        "按明细规则第15行及备注核对拟用授信：不考虑中英文名称差异，先在facility_scopes按提款品种选择对应产品，不把总授信名称或其他承兑/贴现产品当作本次产品。产品、币种、额度和主体分配分别看；不能以人民币/美元额度数字直接比较，也不能仅因译名或循环贷款是多币种授信的允许子集而判不一致。明确矛盾回答no，无法唯一对应回答unknown。"),
    "DRAWDOWN_VS_FACILITY_LETTER__PURPOSE": (
        {"DRAWDOWN_INSTRUCTION": "purpose", "FACILITY_LETTER": "purpose"},
        "按明细规则第34行核对提款用途在适用FOL用途范围内。先结合scope_request中的拟用授信与facility_scopes的产品名称关联对应Purpose，不能按第一页/最后候选取值，更不能把承兑/贴现Purpose套用到循环贷款。只据原文判断，fees等费用条款不可漏读；需贷款人同意的条件不能忽略。无法确定产品或用途条件回答unknown。"),
    "SUPPORTING__GOODS_OR_SERVICE": (
        {"COMMERCIAL_CONTRACT": "goods_or_service", "COMMERCIAL_ORDER": "goods_or_service",
         "PROFORMA_INVOICE": "goods_or_service", "WAYBILL": "goods_or_service",
         "CUSTOMS_DECLARATION": "goods_or_service"},
        "仅按明细规则第53行核对：所列贸易单据商品及已列关键规格相互一致，或合同涵盖订单、订单涵盖发票，发票与运单、报关单一致。结合candidates的原文evidence和visual_state图像核实记录，区分名称翻译/详略与实质规格矛盾；0.80与0.8等格式差异不是矛盾。概括品名未列详细规格本身不推定冲突，也不能声称未列规格已被逐项核验。必须指出的关键识别歧义无法消除才unknown，不仅因字段待核实或LOW_OCR_SCORE就拒绝分析已有清楚证据。本项不判定提款用途是否涵盖商品。"),
    "SUPPORTING__PURPOSE_COVERAGE": (
        {"COMMERCIAL_CONTRACT": "goods_or_service", "COMMERCIAL_ORDER": "goods_or_service",
         "PROFORMA_INVOICE": "goods_or_service", "WAYBILL": "goods_or_service",
         "CUSTOMS_DECLARATION": "goods_or_service", "DRAWDOWN_INSTRUCTION": "purpose"},
        "仅按明细规则第57行核对：提款指令填写的概括贷款用途涵盖所列实际商品，方向是用途范围包含本批商品。不能反向要求每个概括用途都有对应单据：例如用途列货款和服务费而本批是货物，只判断货款是否涵盖该货物，不以缺服务合同否定货款覆盖；这不证明服务费已经核实。本项不判商品间一致、FOL用途或最终批准。根据原文和图像核实候选分析，证据确实不足才unknown。"),
    "SUPPORTING__GOODS_FOL_PURPOSE": (
        {"COMMERCIAL_CONTRACT": "goods_or_service", "COMMERCIAL_ORDER": "goods_or_service",
         "PROFORMA_INVOICE": "goods_or_service", "WAYBILL": "goods_or_service",
         "CUSTOMS_DECLARATION": "goods_or_service", "FACILITY_LETTER": "purpose"},
        "仅按明细规则第60行独立核对：实际采购/服务标的是否符合本次适用FOL贷款用途，以及是否可以使用贷款支付。先结合scope_request的拟用授信选择facility_scopes对应产品的Purpose及支付条件；不把承兑/贴现用途套到循环贷款，不以提款用途涵盖商品或商品间一致代替本项。商品/原材料采购条款、费用条款及贷款人同意条件分别核对。明确不符回答no，符合但有条件须保留条件；无法对应产品或证据不足回答unknown。本项不是最终批准。"),
}


def node_type(rule_id):
    return "parse_quality" if rule_id.startswith('OCR_') or rule_id == 'PARSING_READY' else "business_c1"


def semantic_inputs(task, keys, valid_location, findings, verification, scopes=()):
    """Read facts and provisional parser suggestions without promoting either."""
    evidence, gaps = [], []
    for index, doc in enumerate(task.documents):
        type_code = getattr(doc.type_code, "value", doc.type_code)
        key = keys.get(type_code)
        if not key:
            continue
        fields = doc.fields or {}
        audit = (current_parsing(fields).get("fields") or {}).get(key) or {}
        machine = audit.get("machine") or {}
        decision = field_decisions(doc).get(key) or {}
        value = fields.get(key)
        source = (doc.field_sources or {}).get(key)
        if decision.get("auto_adopted"):
            value, source = decision["working_value"], decision["source"]
        human_status = verification.get(index, {}).get(key)
        if human_status in {"absent_in_source", "masked_in_source"}:
            gaps.append({"doc_code": doc.doc_code, "field_key": key, "codes": [human_status]})
            continue
        reasons = []
        value_kind = "current_value"
        if value in (None, "", [], {}):
            value = decision.get("suggested_value") if decision.get("analysis_eligible") else None
            source = decision.get("source")
            value_kind = "parser_suggestion"
            reasons.append("unverified_suggestion")
        if value in (None, "", [], {}):
            # A rejected normalized value is not a missing original. Supply the
            # existing source excerpts for semantic reference, not that value as
            # a fact. Keep every candidate/issue for the model to resolve.
            excerpts, seen = [], set()
            for candidate in [*candidate_details(machine), {"evidence": machine.get("evidence_refs") or []}]:
                for proof in candidate.get("evidence") or []:
                    if (not isinstance(proof, dict) or not proof.get("text") or
                            type(proof.get("page")) is not int or proof["page"] < 1):
                        continue
                    signature = json.dumps([proof.get("page"), proof.get("bbox"), proof["text"]], ensure_ascii=False)
                    if signature not in seen:
                        excerpts.append(proof)
                        seen.add(signature)
            if excerpts:
                value = "\n".join(proof["text"] for proof in excerpts)
                source = excerpts[0]
                value_kind = "candidate_source_reference"
                reasons.append("normalized_value_unresolved")
        if value in (None, "", [], {}) and type_code == "FACILITY_LETTER" and key == "purpose":
            matching = [s for s in scopes if s["doc_code"] == doc.doc_code and
                        s["clause_heading"].strip().casefold() == "purpose"]
            if matching:
                value = [{k: s[k] for k in ("scope_id", "facility_name", "clause_text", "scope")} for s in matching]
                source = None
                value_kind = "product_scoped_candidates"
        if value in (None, "", [], {}):
            reasons.append("missing_value")
        if isinstance(value, str) and "\ufffd" in value:
            reasons.append("garbled_text")
        if not valid_location(source):
            reasons.append("invalid_location")
        _, no_pass = _field_state(fields, verification.get(index, {}))
        if key in no_pass:
            reasons.append("unverified_field")
        projection = effective_rule_projection(doc).get(key)
        if isinstance(projection, dict) and (projection.get("status") in {"missing", "conflict"}
                or projection.get("value") != value):
            reasons.append("unusable_projection")
        if any(f.get("finding_id") == f"OCR_QUALITY__{doc.doc_code}__{key}"[:96] for f in findings):
            reasons.append("parse_quality_pending")
        if reasons:
            gaps.append({"doc_code": doc.doc_code, "field_key": key, "codes": reasons})
        candidates = candidate_details(machine)
        if not reasons:
            # A current accepted/human value wins over stale machine alternatives.
            candidates = [c for c in candidates if c["normalized_value"] == value]
        if isinstance(source, dict):
            source = {**source, "pdf_file": getattr(doc, "pdf_file", None)}
        evidence.append({"doc_code": doc.doc_code, "type_code": type_code,
                         "field_key": key, "value": value, "source": source,
                         "verification_status": "unverified" if reasons else "verified",
                         "value_kind": value_kind, "issues": machine.get("issues") or [],
                         "selected_candidate_id": machine.get("selected_candidate_id"), "candidates": candidates,
                         "evidence_refs": machine.get("evidence_refs") or [],
                         "scope": machine.get("scope"),
                         "candidate_scopes": machine.get("candidate_scopes") or [c["scope"] for c in candidates if c["scope"]]})
    # Preserve all source-bound FOL clauses; the scalar purpose candidate may
    # represent only one product and must never hide p28/p32/p34 alternatives.
    if any(k == "purpose" and t == "FACILITY_LETTER" for t, k in keys.items()):
        for scope in scopes:
            evidence.append({"doc_code": scope["doc_code"], "type_code": "FACILITY_LETTER",
                "field_key": "facility_terms", "value": scope["clause_text"],
                "source": next(iter(scope["cells"]["clause_text"]["sources"]), None),
                "verification_status": scope["verification_status"], "value_kind": "product_scoped_reference",
                "issues": scope["issues"], "selected_candidate_id": None,
                "candidates": [], "scope": scope["scope"], "candidate_scopes": [scope["scope"]],
                "scope_id": scope["scope_id"], "facility_name": scope["facility_name"],
                "clause_heading": scope["clause_heading"]})
    return evidence, gaps


def run_c1(task, findings, valid_location, *, review_all=True, previous_findings=None, rule_snapshot=None):
    """All business findings share C1; diagnostics stay visible outside it."""
    if not settings.BUSINESS_REVIEW_C1_ENABLED:
        return {'status': 'not_configured', 'version': VERSION, 'runs': [], 'calls': [], 'skipped': [
            {'rule_id': f['rule_id'], 'code': 'disabled', 'reason': 'C1未启用'} for f in findings]}
    from .c1_rule_review import review_rules
    client = C1Client(review_model=(rule_snapshot or {}).get("review_model", "deepseek-v4.1-flash"),
                      allow_escalation="review_model" not in (rule_snapshot or {}))
    output = review_rules(task, findings, client, previous_findings=previous_findings, rule_snapshot=rule_snapshot)
    rows = (output or {}).get('items', {})
    executed = [r for r in rows.values() if r.get('stage') != 'skipped']
    decided = sum(r.get('status') in {'pass', 'fail', 'not_applicable'} for r in executed)
    return {'status': 'completed' if decided == len(rows) else 'partial', 'version': VERSION,
        'review_model': client.review_model,
        'executed_nodes': len(executed), 'decided_nodes': decided, 'unknown_nodes': len(rows)-decided,
        'provisional_nodes': 0, 'runs': [output] if output else [], 'calls': client.calls,
        'retryable': any(r.get('service_error') for r in rows.values()),
        'reused_rule_ids': (output or {}).get('reused_rule_ids', []),
        'skipped': [{'rule_id': f['rule_id'], 'finding_id': f['finding_id'],
                     'code': (rows[f['finding_id']].get('route') or 'not_run') if f['finding_id'] in rows else 'diagnostic',
                     'reason': rows[f['finding_id']]['reason'] if f['finding_id'] in rows else '系统解析质量提示，非业务规则'}
                    for f in findings if f['finding_id'] not in rows or rows[f['finding_id']].get('stage') == 'skipped']}
