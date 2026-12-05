"""Non-waivable evidence and deterministic failures, including historical runs."""


EVIDENCE_RULES = {"PARSING_READY", "FACILITY_APPLICABILITY"}


def _completion_cause(finding):
    """Read current structured causes; adapt only unversioned historical rows.

    An explicit null marks a current result with no additional evidence cause.
    The legacy test is kept exactly as it was, without rewriting its explanation
    or inferring a pass from an ambiguous old result.
    """
    if "completion_cause" in finding:
        return finding["completion_cause"]
    if finding.get("status") == "needs_review" and not finding.get("business_conflict"):
        why = finding.get("why") or ""
        if any(text in why for text in ("未核验不得当作通过", "缺少必需", "字段或必需文件不完整")):
            return "required_evidence_missing"
    return None


def blocking_reason(finding):
    if finding.get("pending_review"):
        return "材料已修改，本项尚未重新审核"
    # Initial AI results can explain a different input/unit/scope. Final
    # approval still requires a recorded disposition of original hard failures.
    if finding.get('hard_rule_difference') and not finding.get('resolution'):
        return "原确定性失败与AI改判存在差异，须核实改判依据并留下处置记录"
    # Re-evaluate on archive rather than trusting an old resolution flag.
    if finding.get("automation_blocked"):
        return "依赖字段尚未核验，须核实后重新审核"
    if finding.get("rule_id") in EVIDENCE_RULES:
        if finding.get("status") not in {"pass", "not_applicable"}:
            diagnostic_only = (finding.get('rule_id') == 'PARSING_READY'
                and finding.get('field_verification_only') is True
                and finding.get('status') == 'needs_review'
                and finding.get('completion_cause') is None)
            if not diagnostic_only:
                return "材料解析或授信适用依据尚未满足，须重新审核"
    if finding.get("tier") == "parse_quality" and finding.get("status") != "pass":
        # A current field doubt is visible context, not a new hard approval gate.
        # A missing location or vision-source diagnostic never gets this marker.
        source_check_satisfied = (
            finding.get('rule_id') == 'OCR_PARSE_QUALITY_REVIEW'
            and finding.get('current_technical_condition') == 'current_source_check_satisfied')
        if finding.get('field_verification_only') is not True and not source_check_satisfied:
            return "原文定位或识别质量尚未满足，须核实后重新审核"
    if finding.get("tier") == "strong_rule" and finding.get("status") == "fail":
        return "确定性硬规则失败，须更正或补证后重新审核"
    if finding.get("status") == "needs_review" and not finding.get("business_conflict"):
        if _completion_cause(finding) == "required_evidence_missing":
            return "必需证据不完整或未核验，须补证后重新审核"
    return None


def completion_blockers(findings):
    return [item for item in findings if blocking_reason(item)]


def resolution_blocking_reason(finding):
    """A missing disposition can block approval without blocking its own entry."""
    return blocking_reason({**finding, "resolution": finding.get("resolution") or {"pending": True}})
