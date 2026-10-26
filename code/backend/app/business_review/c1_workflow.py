"""Bounded production adapter: only explicit semantic nodes with source evidence."""
import json

from ..config import settings
from .c1 import C1Client, Question, VERSION, decide
from .completion_gate import blocking_reason
from ..rule_engine.runner import _field_state, _verification_latest
from .verifications import effective_rule_projection, field_decisions
from ..parsing.current import current_parsing
from .c1_evidence import candidate_details, facility_scopes


# Do not route numeric/identifier/date, external checks or disputed business policy.
SOFT_NODES = {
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
    return "semantic" if rule_id in SOFT_NODES else "deterministic_or_external"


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
        if key in no_pass and not decision.get("auto_adopted"):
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


def run_c1(task, findings, valid_location, *, review_all=False):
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
    client, runs, provisional_nodes = None, [], 0
    verification = _verification_latest(task.documents)
    scopes = facility_scopes(task.documents)
    emitted = {finding["rule_id"] for finding in findings}
    for rule_id in SOFT_NODES.keys() - emitted:
        skip({"rule_id": rule_id}, "node_not_emitted", "本轮规则未产生该语义节点，未调用模型")
    try:
        for finding in findings:
            spec = SOFT_NODES.get(finding["rule_id"])
            # A hard FAIL stays fixed. Only unresolved semantic WARN can be replaced.
            if not spec:
                if finding["raw_status"] == "fail":
                    skip(finding, "completion_blocked", blocking_reason(finding) or "保留原硬失败结论")
                else:
                    skip(finding, "not_semantic_node", "不属于已授权的C1语义节点，保留原规则/专项结论")
                continue
            if finding["raw_status"] == "fail" and finding["rule_id"] not in {
                    "SUPPORTING__GOODS_OR_SERVICE", "SUPPORTING__PURPOSE_COVERAGE"}:
                skip(finding, "completion_blocked", blocking_reason(finding) or "保留原硬失败结论")
                continue
            allowed_statuses = {"warn", "skip"}
            if finding["rule_id"] in {"SUPPORTING__GOODS_OR_SERVICE", "SUPPORTING__PURPOSE_COVERAGE"}:
                allowed_statuses.add("fail")
            if finding["raw_status"] not in allowed_statuses:
                skip(finding, "raw_status_not_warn", "原规则为通过、不适用或硬失败，未进入C1",
                     raw_status=finding["raw_status"])
                continue
            if finding.get("applicable") is False or finding.get("applicability") == "not_applicable":
                skip(finding, "explicitly_not_applicable", "本项已明确不适用，不重复调用C1")
                continue
            keys, proposition = spec
            fol_node = (finding["rule_id"].startswith("DRAWDOWN_VS_FACILITY_LETTER__") or
                        finding["rule_id"] == "SUPPORTING__GOODS_FOL_PURPOSE")
            node_scopes = scopes if fol_node else []
            evidence, gaps = semantic_inputs(task, keys, valid_location, findings, verification, node_scopes)
            blocker = blocking_reason(finding)
            provisional = bool(gaps or blocker or finding["raw_status"] in {"skip", "fail"} or node_scopes)
            required_types = ({"DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"}
                              if finding["rule_id"].startswith("DRAWDOWN_VS_FACILITY_LETTER__") else
                              {"DRAWDOWN_INSTRUCTION"} if finding["rule_id"] == "SUPPORTING__PURPOSE_COVERAGE" else set())
            evidence_types = {e["type_code"] for e in evidence}
            if finding["rule_id"] == "SUPPORTING__GOODS_FOL_PURPOSE":
                required_types = {"FACILITY_LETTER"}
                if not evidence_types & (set(keys) - {"FACILITY_LETTER"}):
                    gaps.append({"doc_code": "TRADE_DOCUMENTS", "field_key": "goods_or_service",
                                 "codes": ["missing_goods_context"]})
            for missing_type in sorted(required_types - evidence_types):
                gaps.append({"doc_code": missing_type, "field_key": keys[missing_type],
                             "codes": ["missing_document_or_context"]})
            if len(evidence) < 2:
                gaps.append({"doc_code": finding["rule_id"], "field_key": "comparison_context",
                             "codes": ["partial_comparison_context"]})
            # Missing fields/counts are model context, not an entry gate. C1 can
            # use the remaining originals/candidates/scopes or answer unknown.
            provisional = provisional or bool(gaps) or not evidence
            if client is None:
                client = C1Client(settings.BUSINESS_REVIEW_JEV_BASE_URL,
                                  settings.BUSINESS_REVIEW_JEV_API_KEY.get_secret_value(),
                                  settings.BUSINESS_REVIEW_LLM_BASE_URL,
                                  settings.BUSINESS_REVIEW_LLM_API_KEY.get_secret_value(),
                                  timeout=settings.BUSINESS_REVIEW_C1_TIMEOUT,
                                  glm_timeout=settings.BUSINESS_REVIEW_C1_GLM_TIMEOUT)
            if provisional:
                proposition += (" 本次仅对未核实识别建议作初审参考分析，不是已核实事实或放行结论。"
                                "识别状态待核实不等于业务不符；结合原文、各候选作用范围和明确的图像核实记录进行判断。"
                                "保留真实冲突及缺失证据的不确定性，不根据缺口推定一致；乱码字段不可臆测，无法判断回答unknown。")
            question = Question(finding["rule_id"], proposition)
            state = {"evidence": evidence, "gaps": gaps, "analysis_only": True} if provisional else evidence
            if node_scopes:
                request, request_gaps = semantic_inputs(task, {"DRAWDOWN_INSTRUCTION": "facility"},
                    valid_location, findings, verification)
                state.update(facility_scopes=node_scopes, scope_request=request, scope_request_gaps=request_gaps)
                # Clause text and full source metadata already live under scopes.
                # Reference their IDs here; never drop a different product/scope.
                state['evidence'] = [
                    {k: e[k] for k in ('scope_id', 'doc_code', 'field_key', 'verification_status')}
                    if e.get('scope_id') in {s['scope_id'] for s in node_scopes} else e
                    for e in evidence]
            output = decide(json.dumps(state, ensure_ascii=False), [question], client)
            row = output["items"][question.id]
            # `decide()` already owns the C1 route: Jev threshold, DeepSeek
            # agreement, or GLM final review. Do not add a second probability or
            # location gate after that route. Only concrete missing material,
            # missing value, or an explicit conflict keeps an otherwise valid
            # model answer provisional; parser quality labels and unresolved
            # normalization are context for the model, not automatic vetoes.
            substantive_gaps = any(code in {
                "missing_document_or_context", "missing_goods_context", "missing_value",
                "conflict", "CONFLICTING_VALUES"}
                for gap in gaps for code in gap.get("codes", []))
            effective_stage = row.get("stage") in {"jev", "deepseek_agreement", "glm"}
            if provisional and effective_stage and row.get("value") is not None and not substantive_gaps:
                provisional = False
                finding["initial_review_basis"] = {"kind": "c1_decision_stage",
                    "stage": row.get("stage"), "final_approval": False}
                finding["automation_blocked"] = False
            finding["c1"] = output
            finding["tier"] = "semantic_c1_reference" if provisional else "semantic_c1"
            # Evidence links stay attached to the current task/run, never generated by LLM.
            finding["c1_evidence"] = evidence
            if node_scopes:
                finding["c1_facility_scopes"] = node_scopes
            if provisional:
                provisional_nodes += 1
                reference = {"status": "unverified", "value": row["value"], "value_origin": "ai",
                             "why": ("候选文字初步判断：" + ("语义一致" if row["value"] is True else
                                     "存在差异" if row["value"] is False else "无法判断") + "；" + row["reason"]), "gaps": gaps,
                             "notice": "基于未核实建议值的AI初审参考，不是已核实事实或放行结论。请核实冲突或缺口后重跑。",
                             "evidence": [[e["doc_code"] + " · " + e["field_key"], e["value"],
                                           e["verification_status"], e["source"]] for e in evidence]}
                if gaps:
                    reference["notice"] += " 本项缺口：" + "；".join(
                        gap["doc_code"] + "." + gap["field_key"] + "（" + "、".join(gap["codes"]) + "）" for gap in gaps)
                finding["candidate_reference"] = reference
                finding["c1_analysis_only"] = True
                finding["status"] = "needs_review"
                finding["requires_resolution"] = True
                finding["automation_blocked"] = True
            else:
                finding["why"] = row["reason"] + "；仅为本项语义判定，最终贷款结论由审核人提交。"
            if not provisional and row["value"] is not None:
                finding["status"] = "pass" if row["value"] else "fail"
                finding["requires_resolution"] = not row["value"]
            runs.append(output)
        if review_all:
            from .c1_rule_review import review_rules
            if client is None:
                client = C1Client(settings.BUSINESS_REVIEW_JEV_BASE_URL,
                    settings.BUSINESS_REVIEW_JEV_API_KEY.get_secret_value(), settings.BUSINESS_REVIEW_LLM_BASE_URL,
                    settings.BUSINESS_REVIEW_LLM_API_KEY.get_secret_value(), timeout=settings.BUSINESS_REVIEW_C1_TIMEOUT,
                    glm_timeout=settings.BUSINESS_REVIEW_C1_GLM_TIMEOUT)
            batch = review_rules(task, findings, client)
            if batch:
                runs.append(batch)
                reviewed = {f['rule_id'] for f in findings if f.get('c1_review')}
                skipped = [s for s in skipped if s.get('rule_id') not in reviewed]
        items = [item for run in runs for item in run["items"].values()]
        unknown = sum(item["value"] is None for item in items)
        decided = sum(item["value"] is not None for finding in findings
                      if not finding.get("c1_analysis_only") for item in (finding.get("c1") or {}).get("items", {}).values())
        decided += sum(f.get('c1_review', {}).get('value') is not None for f in findings)
        status = ("no_eligible_nodes" if not items else "awaiting_review" if provisional_nodes == len(items) or not decided
                  else "partial" if provisional_nodes or unknown else "completed")
        return {"status": status, "version": VERSION, "executed_nodes": len(items),
                "decided_nodes": decided, "unknown_nodes": unknown,
                "provisional_nodes": provisional_nodes,
                "threshold": .9, "runs": runs, "skipped": skipped, "calls": client.calls if client else []}
    finally:
        if client:
            client.close()
