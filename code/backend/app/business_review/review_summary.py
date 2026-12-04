"""One read-only business summary for the workbench and supporting-material export.

No text classifier or verdict inference: use saved model verdicts and provenance.
Only identical statements, or an explicit issue key, share an action item.
"""
from collections import Counter

from .read_projection import display_review
from .c1_workflow import node_type

RISK_RANK = {'high': 3, 'medium': 2, 'low': 1}


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _doc_ids(value):
    if isinstance(value, dict):
        result = {value['doc_id']} if type(value.get('doc_id')) is int else set()
        for child in value.values():
            result.update(_doc_ids(child))
        return result
    if isinstance(value, list):
        return set().union(*(_doc_ids(child) for child in value)) if value else set()
    return set()


def summary_section(findings):
    items = {}
    technical_count = 0
    diagnostic_count = 0
    disabled_count = 0
    active_findings = []
    for finding in findings:
        # Source identity, not text or risk level, distinguishes parser notes.
        # Preserve their full stored findings in the existing detail projection.
        if finding.get('tier') == 'parse_quality' or node_type(finding.get('rule_id') or '') == 'parse_quality':
            diagnostic_count += 1
            continue
        current_config = finding.get('current_rule_configuration')
        if isinstance(current_config, dict) and current_config.get('enabled') is False:
            # A disabled rule is deliberately not a business pass/fail item.
            # Keep its finding available in the detail view, but prevent an old
            # risk level from surviving in the compact summary.
            disabled_count += 1
            continue
        active_findings.append(finding)
        status = finding.get('status')
        review = finding.get('c1_review') or {}
        diagnostics = review.get('analysis_diagnostics') or []
        # An execution/format failure is not a customer business problem.
        technical = bool(review.get('service_error')) or (
            status == 'needs_review' and bool(diagnostics) and not review.get('review_issue')
            and any((entry.get('original_result') or {}).get('status') in {'pass', 'not_applicable'}
                    for entry in review.get('trace') or [] if isinstance(entry, dict)))
        technical_count += int(technical)
        if status not in {'fail', 'needs_review'} or technical:
            continue
        reminder = finding.get('reminder') or []
        reminder = reminder if isinstance(reminder, list) else [reminder]
        actions = list(dict.fromkeys(v.strip() for v in reminder if isinstance(v, str) and v.strip()))
        reason = finding.get('reason') or finding.get('why') or '尚无具体判断说明'
        # review_issue is a category, not a shared business cause identity.
        explicit_key = finding.get('summary_issue_key') or review.get('summary_issue_key')
        issue_reason = finding.get('summary_issue_reason') or review.get('summary_issue_reason')
        missing_cause = status == 'needs_review' and (
            finding.get('review_issue') or review.get('review_issue')) == 'missing_evidence'
        scope = (finding.get('transaction_scope') or {}).get('payment_doc_id')
        subject_id = finding.get('subject_id') or (finding.get('subject_scope') or {}).get('id')
        if subject_id is not None:
            scope = ('subject', str(subject_id), scope)
        fid = finding.get('finding_id') or finding.get('rule_id')
        subrules = finding.get('subrule_results') or review.get('subrule_results') or []
        independent_risk = (status == 'fail' or finding.get('hard_rule_difference') or finding.get('automation_blocked')
            or any(isinstance(subrule, dict) and subrule.get('status') == 'fail' for subrule in subrules))
        key = ('finding', fid) if independent_risk else (
            ('issue', scope, explicit_key.strip()) if missing_cause and isinstance(explicit_key, str) and explicit_key.strip()
            and isinstance(issue_reason, str) and issue_reason.strip()
            else ('statement', scope, status, reason, tuple(actions)))
        risk = finding.get('risk_level') if finding.get('risk_level') in RISK_RANK else None
        if key not in items:
            items[key] = {'key': fid, 'title': finding.get('rule_name') or finding.get('rule_id') or '检查项',
                'reason': reason, 'actions': actions, 'finding_ids': [], 'affected_checks': [],
                'status': status, 'risk_level': risk}
            if key[0] == 'issue' and isinstance(issue_reason, str) and issue_reason.strip():
                items[key]['reason'] = issue_reason.strip()
        item = items[key]
        if fid not in item['finding_ids']:
            item['finding_ids'].append(fid)
            item['affected_checks'].append({'finding_id': fid,
                'name': finding.get('rule_name') or finding.get('rule_id') or '检查项',
                **({'subject_label': finding['subject_label']} if finding.get('subject_label') else {})})
        if RISK_RANK.get(risk, 0) > RISK_RANK.get(item['risk_level'], 0):
            item['risk_level'] = risk
        if status == 'fail':
            item['status'] = 'fail'
        for action in actions:
            if action not in item['actions']:
                item['actions'].append(action)
    ordered = sorted(items.values(), key=lambda item: (
        -RISK_RANK.get(item['risk_level'], 0), item['status'] != 'fail'))
    if ordered:
        message = '；'.join(item['title'] + '：' + '；'.join(dict.fromkeys([item['reason'], *item['actions']]))
                            for item in ordered)
    elif technical_count or disabled_count:
        message = '部分检查尚未完成（含停用未执行项），已有结果与执行说明见审核详情。'
    elif findings:
        message = '本组检查未发现需处理的问题。'
    else:
        message = '暂无对应审核结果。'
    return {'items': ordered, 'technical_count': technical_count, 'diagnostic_count': diagnostic_count,
        'finding_ids': [finding.get('finding_id') for finding in findings],
        'status_counts': dict(Counter(finding.get('status') for finding in active_findings)),
        'disabled_count': disabled_count, 'message': message}


def build_review_summary(findings, documents):
    """Build the same detached business projection from compact or full stored rows."""
    displayed, _ = display_review(findings, {})
    payments = { _get(doc, 'id'): doc for doc in documents
                if getattr(_get(doc, 'type_code'), 'value', _get(doc, 'type_code')) == 'PAYMENT_INSTRUCTION'}
    buckets = {'general': [], **{f'payment:{pid}': [] for pid in payments}, 'compliance': []}
    for finding in displayed:
        scope = (finding.get('transaction_scope') or {}).get('payment_doc_id')
        if finding.get('dimension') == 'E':
            key = 'compliance'
        elif scope is not None:
            key = f'payment:{scope}' if scope in payments else 'general'
        else:
            refs = _doc_ids(finding.get('related_fields')) | _doc_ids(finding.get('evidence')) | _doc_ids(finding.get('evidence_refs'))
            matches = set(payments) & refs
            key = f'payment:{next(iter(matches))}' if len(matches) == 1 else 'general'
        buckets[key].append(finding)
    sections = []
    for key, rows in buckets.items():
        pid = int(key.split(':')[1]) if key.startswith('payment:') else None
        title = '合规分析' if key == 'compliance' else '提款、授信与全案检查' if key == 'general' else f"本笔审核要点 · {_get(payments[pid], 'doc_code')}"
        sections.append({'key': key, 'payment_doc_id': pid, 'title': title, **summary_section(rows)})
    return {'schema': 'business-review-summary/1', 'sections': sections}
