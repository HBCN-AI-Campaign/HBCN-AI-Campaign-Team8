"""Non-waivable evidence and deterministic failures, including historical runs."""


EVIDENCE_RULES = {"PARSING_READY", "FACILITY_APPLICABILITY"}


def blocking_reason(finding):
    # Initial AI results can explain a different input/unit/scope. Final
    # approval still requires a recorded disposition of original hard failures.
    if finding.get('hard_rule_difference') and not finding.get('resolution'):
        return "原确定性失败与AI改判存在差异，须核实改判依据并留下处置记录"
    # Re-evaluate on archive rather than trusting an old resolution flag.
    if finding.get("automation_blocked"):
        return "依赖字段尚未核验，须核实后重新审核"
    if finding.get("rule_id") in EVIDENCE_RULES:
        if finding.get("status") not in {"pass", "not_applicable"}:
            return "材料解析或授信适用依据尚未满足，须重新审核"
    if finding.get("tier") == "parse_quality" and finding.get("status") != "pass":
        return "原文定位或识别质量尚未满足，须核实后重新审核"
    if finding.get("tier") == "strong_rule" and finding.get("status") == "fail":
        return "确定性硬规则失败，须更正或补证后重新审核"
    # Legacy snapshots predate automation_blocked. Preserve their explicit
    # unverified/evidence gaps rather than allowing acknowledge to erase them.
    why = finding.get("why") or ""
    if finding.get("status") == "needs_review" and not finding.get("business_conflict"):
        if any(text in why for text in ("未核验不得当作通过", "缺少必需", "字段或必需文件不完整")):
            return "必需证据不完整或未核验，须补证后重新审核"
    return None


def completion_blockers(findings):
    return [item for item in findings if blocking_reason(item)]
