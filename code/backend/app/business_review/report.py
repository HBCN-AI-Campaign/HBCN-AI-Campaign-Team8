"""Self-contained, printable business-review report rendering."""
from __future__ import annotations

from html import escape
import json
import math
from ..parsing.current import current_parsing
from .read_projection import display_current_suggestion


STATUS_LABELS = {
    "pass": "通过",
    "fail": "不一致",
    "needs_review": "无法比较 / 未核验（待人工核实）",
    "not_applicable": "未执行或不适用（非通过）",
}
RISK_LABELS = {"high": "高风险", "medium": "中风险", "low": "低风险"}
TASK_STATUS_LABELS = {
    "pending": "待处理", "ai_reviewing": "智能审核中", "to_recheck": "待复核",
    "need_supplement": "待补件", "completed": "已完成",
}


def _display(value) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return str(value)


def _risk_level(finding: dict) -> str | None:
    """Project only a valid final risk; a failed C1 execution cannot certify an old grade."""
    review = finding.get("c1_review")
    if isinstance(review, dict) and isinstance(review.get("service_error"), str) and review["service_error"]:
        return None
    level = finding.get("risk_level")
    return level if isinstance(level, str) and level in RISK_LABELS else None


def _location(source) -> str:
    if not isinstance(source, dict):
        return ""
    parts = []
    file_name = source.get("pdf_file") or source.get("file")
    page = source.get("page")
    bbox = source.get("bbox")
    if file_name:
        parts.append(str(file_name))
    if type(page) is int and page > 0:
        parts.append(f"第 {page} 页")
    valid_box = (isinstance(bbox, (list, tuple)) and len(bbox) == 4
                 and all(isinstance(v, (int, float)) and math.isfinite(v) and 0 <= v <= 1 for v in bbox)
                 and bbox[2] > bbox[0] and bbox[3] > bbox[1])
    if type(page) is int and page > 0 and valid_box:
        parts.append("坐标框 " + ", ".join(_display(value) for value in bbox))
    else:
        parts.append("无法定位：缺少有效页码/BBox")
    return " · ".join(parts)


def _evidence_text(evidence) -> str:
    rows = []
    if not isinstance(evidence, list):
        return _display(evidence)
    for row in evidence:
        if isinstance(row, (list, tuple)):
            cells = [str(value) for value in row[:3] if value is not None and not isinstance(value, (dict, list)) and str(value)]
            text = "：".join(cells)
            source = row[3] if len(row) > 3 else None
            location = _location(source)
            rows.append(text + (f"（{location}）" if location else ""))
        else:
            rows.append(_display(row))
    return "\n".join(value for value in rows if value) or "无结构化证据记录"


def render_business_review_report(task, run, events=(), *, process_report: bool = False,
                                  is_current: bool = True) -> str:
    """Render escaped HTML suitable for download or browser print-to-PDF.

    `is_current=False`（材料已变）时报告必须显式写明"基于历史版本"，防止把旧结论当当前结论。
    """
    from .c1_workflow import node_type
    from .rule_settings import review_version_binding
    version = review_version_binding(run, task.task_code)
    findings = run.findings or []
    business_findings = [f for f in findings
                         if f.get("tier") != "parse_quality" and node_type(f["rule_id"]) == "business_c1"]
    business_ids = {id(finding) for finding in business_findings}
    diagnostic_count = len(findings) - len(business_findings)
    from .service import unresolved_findings
    pending_count = len(unresolved_findings(run))
    counts = {key: 0 for key in ("pass", "fail", "needs_review", "not_applicable")}
    for finding in business_findings:
        status = finding.get("status")
        if status in counts:
            counts[status] += 1
    risk_counts = {**{level: 0 for level in RISK_LABELS}, "unrated": 0}
    for finding in business_findings:
        risk_counts[_risk_level(finding) or "unrated"] += 1
    risk_summary = " ".join(
        f'<span class="risk risk-{level}">{label} {risk_counts[level]}</span>'
        for level, label in (*RISK_LABELS.items(), ("unrated", "未评定"))
    )
    requires_resolution = sum(1 for finding in business_findings if finding.get("requires_resolution"))
    counts_line = (
        f"业务规则 {len(business_findings)} 项 · 通过 {counts['pass']} · 不一致 {counts['fail']} · "
        f"无法比较/未核验 {counts['needs_review']} · 未执行或不适用 {counts['not_applicable']} · "
        f"业务项需人工处置 {requires_resolution}"
    )
    technical_counts = f"当前未解除事项 {pending_count}（含解析及硬边界） · 解析诊断 {diagnostic_count} 项"
    reviewed = [f['c1_review'] for f in business_findings
                if f.get('c1_review') and f['c1_review'].get('stage') != 'skipped']
    if reviewed:
        technical_counts += f" · C1规则复核 {len(reviewed)} 项（已判断 {sum(r.get('status') != 'needs_review' for r in reviewed)}，未决 {sum(r.get('status') == 'needs_review' for r in reviewed)}）"
    document_rows = []
    coverage_rows = []
    # A historical run does not own today's replaced originals or edited values.
    # No immutable document snapshot is stored on the run; do not mix versions.
    for document in task.documents if is_current else []:
        from .verifications import field_decisions
        decisions = field_decisions(document)
        fields = []
        sources = document.field_sources or {}
        audit = current_parsing(document.fields)
        audit_fields = audit.get("fields", {})
        for key, value in sorted((document.fields or {}).items()):
            if key.startswith("_"):
                continue
            field_audit = audit_fields.get(key, {})
            machine = field_audit.get("machine", {})
            quality = (decisions.get(key) or {}).get("verification_status", "unverified")
            issues = machine.get("issues", [])
            source = sources.get(key) or machine.get("source")
            location = _location(source) or "无法定位"
            candidates = [candidate.get("raw_value") for candidate in machine.get("candidates", [])
                          if isinstance(candidate, dict) and not candidate.get("superseded") and candidate.get("raw_value")]
            if machine.get("raw_value"): candidates.insert(0, machine["raw_value"])
            suggested = (decisions.get(key) or {}).get("suggested_value")
            if suggested is not None:
                candidates.insert(0, suggested)
            candidate_text = "；".join(dict.fromkeys(str(candidate) for candidate in candidates)) or "—"
            decision = decisions.get(key) or {}
            verification_detail = [str(quality), "；".join(str(issue) for issue in issues)]
            if decision.get('reason'):
                verification_detail.append("原因：" + str(decision['reason']))
            if decision.get('reminder'):
                verification_detail.append("提醒：" + _display(decision['reminder']))
            references = decision.get('evidence_refs') or []
            reference_html = ("<details><summary>字段来源引文（待按原件核实）</summary><pre>" +
                              escape(_display(references)) + "</pre></details>" if references else "")
            fields.append(
                "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    escape(str(key)), escape(_display(value)), escape(candidate_text), escape(location),
                    escape("\n".join(value for value in verification_detail if value)) + reference_html,
                )
            )
            if "amount" in key.lower() or machine.get("label") == "金额":
                coverage_rows.append("<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    escape(str(document.doc_code)), escape(str(key)),
                    escape("有值，仍须结合审核证据核验" if value is not None and value != "" else "缺失 / 无法比较；金额链未核验"),
                ))
        errors = audit.get("document_errors", [])
        error_codes = sorted({str(item.get("code", "UNKNOWN")) if isinstance(item, dict) else str(item) for item in errors})
        error_note = "；".join(error_codes) or "无文档级错误码；字段仍按各自状态复核"
        document_rows.append(
            "<section><h3>{} · {}</h3><p>原件：{}</p><p>材料 SHA-256：{} · 解析回执：{}</p><p>解析提示：{}</p><table><thead><tr><th>字段</th><th>当前保存值（以核验状态为准）</th><th>建议值／候选原文（待核实不作通过依据）</th><th>原文位置</th><th>核验状态 / 原因</th></tr></thead><tbody>{}</tbody></table></section>".format(
                escape(str(document.doc_code)),
                escape(str(getattr(document.type_code, "value", document.type_code))),
                escape(_display(document.pdf_file)),
                escape(_display(audit.get("source_sha256"))),
                escape(_display(audit.get("run_id"))),
                escape(error_note),
                "".join(fields) or '<tr><td colspan="5">无字段记录</td></tr>',
            )
        )

    finding_rows = []
    for finding in findings:
        is_business = id(finding) in business_ids
        finding = display_current_suggestion(finding)
        risk_level = _risk_level(finding) if is_business else None
        risk_label = RISK_LABELS.get(risk_level, "未评定")
        risk_badge = (f'<span class="risk risk-{risk_level or "unrated"}">{risk_label}</span>'
                      if is_business else '<span class="diagnostic">解析诊断（不计业务风险）</span>')
        risk_reason = finding.get("risk_reason")
        risk_reason_html = (
            '<p class="risk-reason"><strong>本次风险理由：</strong>{}</p>'.format(escape(risk_reason.strip()))
            if risk_level and isinstance(risk_reason, str) and risk_reason.strip() else ""
        )
        resolution = finding.get("resolution") or {}
        advisory = (run.advisories or {}).get(finding.get("finding_id"), {})
        resolution_html = ""
        if finding.get('previous_resolution'):
            resolution_html += '<p><strong>{}：</strong>{}</p>'.format(
                '历史处置（已失效，须重新复核）' if finding.get('resolution_review_required') else '历史处置（保留追溯）',
                escape(_display(finding['previous_resolution'])))
        if resolution:
            resolution_html += "<p><strong>人工处置：</strong>{}；{}；{}；{}</p>".format(
                escape(_display(resolution.get("action"))),
                escape(_display(resolution.get("actor_name"))),
                escape(_display(resolution.get("recorded_at"))),
                escape(_display(resolution.get("reason"))),
            )
        advisory_html = ""
        if finding.get('tier') != 'parse_quality':
            revision = finding.get('rule_revision')
            version_text = ('v' + str(revision['version']) + ' · ' + revision['content_hash'][:12]
                            if revision else '历史未记录规则版本')
            advisory_html += '<p><strong>本次规则版本：</strong>{}</p>'.format(escape(version_text))
            if revision:
                advisory_html += '<p><strong>本次字段关联：</strong>{}</p>'.format(
                    escape(_display(finding.get('related_fields') or [])))
        if advisory:
            citations = "；".join(
                _display(item.get("label") or item.get("source") or item.get("id"))
                for item in advisory.get("citations", []) if isinstance(item, dict)
            )
            advisory_html += "<p><strong>AI参考（不构成审批结论）：</strong>{}<br><strong>引用：</strong>{}</p>".format(
                escape(_display(advisory.get("answer"))), escape(citations or "无")
            )
            if advisory.get("full_answer") and advisory["full_answer"] != advisory.get("answer"):
                advisory_html += "<details><summary>展开AI完整原文（上方为系统摘要）</summary><pre>{}</pre></details>".format(
                    escape(advisory["full_answer"]))
        reference = finding.get('candidate_reference') or {}
        if finding.get('c1_review'):
            review = finding['c1_review']
            original = finding.get('rule_result_before_c1') or {}
            review_label = 'C1未执行（规则设置已停用）' if review.get('stage') == 'skipped' else 'C1规则复核'
            advisory_html += "<p><strong>{}：</strong>{}；{}；{}<br><strong>规则原结论：</strong>{}</p>".format(
                review_label,
                escape(_display(review.get('status'))), escape(_display(review.get('stage'))),
                escape(_display(review.get('reason'))), escape(_display(original.get('status'))))
            advisory_html += '<p><strong>提醒（不改变初判状态）：</strong>{}</p>'.format(escape(_display(finding.get('reminder'))))
        if reference:
            advisory_html += "<p><strong>待核实的文字比对参考：</strong>{}</p><p>{}</p><pre>{}</pre>".format(
                escape(_display(reference.get('why'))), escape(_display(reference.get('notice'))),
                escape(_evidence_text(reference.get('evidence'))))
        subject_label = finding.get('subject_label')
        subject_title = ' · ' + escape(subject_label.strip()) if isinstance(subject_label, str) and subject_label.strip() else ''
        finding_rows.append(
            "<section><h3><span class='status'>初判：{}</span> {} {} · {}</h3>{}<details class='finding-detail'><summary>查看判定说明、建议与证据</summary><p>{}</p><p><strong>建议：</strong>{}</p><pre>{}</pre>{}{}</details></section>".format(
                escape(STATUS_LABELS.get(finding.get("status"), _display(finding.get("status")))),
                risk_badge,
                escape(_display(finding.get("rule_id"))),
                escape(_display(finding.get("rule_name"))) + subject_title,
                risk_reason_html,
                escape(_display(finding.get("why"))),
                escape(_display(finding.get("suggestion"))),
                escape(_evidence_text(finding.get("evidence"))),
                resolution_html,
                advisory_html,
            )
        )

    event_rows = []
    for event in events:
        event_rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                escape(_display(event.get("created_at"))),
                escape(_display(event.get("actor_name"))),
                escape(_display(event.get("action"))),
                escape(_display(event.get("finding_id"))),
                escape(_display(event.get("reason"))) + (
                    '<pre>' + escape(_display(event['detail'])) + '</pre>'
                    if (event.get('detail') or {}).get('operation') == 'correct_resolution' else ''),
            )
        )

    decision = run.decision_model or {"status": "not_configured"}
    report_title = "跨境汇通——信贷服务智审平台 · 业务审核过程报告" if process_report else "跨境汇通——信贷服务智审平台 · 业务审核报告"
    # 诚实口径（硬约束）：未决项一律不得呈现为通过；结论先行；并写明所依据的审核版本。
    report_notice = (
        f"本报告含 {pending_count} 项待核实（未决项未计入通过）；"
        "本报告不构成审核通过结论，不得据以放行。"
        + ("材料变化后本报告失效。" if process_report else "审核结论须由有权限人员按当前审核版本确认。")
    )
    if not process_report and is_current and not pending_count and getattr(task.status, 'value', task.status) == 'completed':
        report_notice = '本任务已由有权限人员按本审核版本完成终审归档；AI初判与人工处置分别列示，归档操作见留痕。'
    if not is_current:
        report_notice += " 材料已变化：本报告基于历史版本，不能作为当前结论。"
    from .cases import case_for_task
    case = case_for_task(task)
    case_note = escape(f"{case['title']}：{case['focus']}" if case else "按本任务关联材料逐项审核；未核验项保留未决。")
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{report_title} - {task_code}</title>
<meta name="business-review-version-schema" content="{version_schema}">
<meta name="business-review-version-status" content="{version_status}">
<meta name="business-review-run-id" content="{version_run_id}">
<meta name="business-review-input-hash" content="{version_input_hash}">
<meta name="business-review-rule-snapshot-status" content="{rule_snapshot_status}">
<meta name="business-review-rule-snapshot-hash" content="{rule_snapshot_hash}">
<meta name="business-review-binding-hash" content="{version_binding_hash}">
<style>
body{{font:14px/1.6 Arial,"Microsoft YaHei",sans-serif;color:#202a35;margin:32px auto;max-width:1040px;padding:0 24px}}
h1{{font-size:24px;margin:0 0 8px}}h2{{font-size:18px;margin:28px 0 10px;border-bottom:1px solid #ccd4dc;padding-bottom:6px}}
h3{{font-size:15px;margin:0 0 8px}}section{{margin:14px 0;padding:12px 0;border-bottom:1px solid #e5e9ed;break-inside:avoid}}
.meta{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 20px}}.status{{color:#475467}}.notice{{border-left:4px solid #d18a16;background:#fff7e6;padding:10px 14px;margin:14px 0}}
.risk{{display:inline-block;border:1px solid currentColor;border-radius:4px;padding:0 5px;margin:2px 4px 2px 0;font-weight:700;white-space:nowrap}}
.risk-high{{color:#cf2f24}}.risk-medium{{color:#b45309}}.risk-low{{color:#1c7a43}}.risk-unrated,.diagnostic{{color:#667085}}
.risk-reason{{white-space:pre-wrap;overflow-wrap:anywhere}}
details{{margin:8px 0}}summary{{cursor:pointer;color:#155b92;font-weight:600}}.tech-meta{{background:#f6f8fa;padding:8px 12px;border-radius:6px}}
table{{width:100%;border-collapse:collapse;margin-top:8px}}th,td{{border:1px solid #d7dde3;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}}
th{{background:#f2f5f7}}pre{{font:12px/1.5 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;background:#f6f8f9;padding:8px}}
.muted{{color:#586575}}@media print{{body{{margin:12mm auto;padding:0;max-width:none}}a{{color:inherit;text-decoration:none}}details:not([open]) > :not(summary){{display:block!important}}}}
</style></head><body>
<h1>{report_title}</h1><div class="notice">{report_notice}<br><strong>结论先行：</strong>{counts_line}<br><strong>业务实例风险（与初判和人工处置分开，解析诊断不计）：</strong>{risk_summary}</div>
<div class="meta"><div><strong>任务编号：</strong>{task_code}</div><div><strong>借款人：</strong>{borrower}</div>
<div><strong>提款金额：</strong>{currency} {amount}</div><div><strong>任务状态：</strong>{task_status}</div>
<div><strong>审核时间：</strong>{created_at}</div></div>
<details class="tech-meta"><summary>审核技术信息</summary><div class="meta"><div><strong>审核批次：</strong>{run_id}</div>
<div><strong>审核输入指纹：</strong>{input_hash}</div><div><strong>第二层决策模型：</strong>{decision_status}（门槛 {decision_threshold}）</div>
<div><strong>规则快照：</strong>{rule_snapshot_status} · {rule_snapshot_hash}</div>
<div><strong>版本绑定指纹：</strong>{version_binding_hash}</div>
<div><strong>执行与诊断计数：</strong>{technical_counts}</div></div></details>
<h2>本套关注点与共同金额覆盖问题</h2><p>{case_note}</p>
<details><summary>审核口径说明</summary><p>金额字段缺失、币种不明或交易链证据不完整时，相关比较为无法比较 / 未核验；其他可执行检查继续。人工复核进入待办，本报告不自动放行。</p></details>
<table><thead><tr><th>材料</th><th>金额字段</th><th>覆盖情况</th></tr></thead><tbody>{coverage}</tbody></table>
<h2>单据字段与原文位置</h2>{documents}
<h2>规则结论与人工复核</h2>{findings}
<h2>操作留痕</h2><table><thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>审核项</th><th>理由</th></tr></thead><tbody>{events}</tbody></table>
</body></html>""".format(
        report_title=escape(report_title),
        report_notice=escape(report_notice),
        counts_line=escape(counts_line),
        technical_counts=escape(technical_counts),
        risk_summary=risk_summary,
        case_note=case_note,
        coverage="".join(coverage_rows) or '<tr><td colspan="3">无可用金额字段；金额链未核验</td></tr>',
        task_code=escape(_display(task.task_code)),
        borrower=escape(_display(task.borrower)),
        currency=escape(_display(task.drawdown_currency)),
        amount=escape(_display(task.drawdown_amount)),
        task_status=escape(TASK_STATUS_LABELS.get(getattr(task.status, "value", task.status),
                                                  _display(getattr(task.status, "value", task.status)))),
        run_id=escape(_display(run.id)),
        created_at=escape(_display(run.created_at)),
        input_hash=escape(_display(run.input_hash)),
        version_schema=escape(version['schema']),
        version_status=escape(version['status']),
        version_run_id=escape(_display(version['run_id'])),
        version_input_hash=escape(_display(version['input_hash'])),
        rule_snapshot_status=escape(version['rule_snapshot_status']),
        rule_snapshot_hash=escape(_display(version['rule_snapshot_hash'])),
        version_binding_hash=escape(_display(version['binding_hash'])),
        decision_status=escape(_display(decision.get("status"))),
        decision_threshold=escape(_display(decision.get("threshold"))),
        documents="".join(document_rows) or ("<p>历史版本原件快照未保存在本审核记录中；不以当前材料替代展示。</p>"
                                             if not is_current else "<p>无单据记录</p>"),
        findings="".join(finding_rows) or "<p>无业务审核项</p>",
        events="".join(event_rows) or '<tr><td colspan="5">无操作记录</td></tr>',
    )
