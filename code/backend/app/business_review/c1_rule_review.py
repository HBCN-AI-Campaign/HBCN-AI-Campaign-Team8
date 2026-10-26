"""One shared C1 batch for business rules not already decided by specialized C1."""
import json

from .c1 import Question, decide
from .verifications import field_decisions
from ..parsing.current import current_parsing


def review_rules(task, findings, client):
    selected = {f['rule_id']: f for f in findings if not f.get('c1') and
        f.get('tier') != 'parse_quality' and not f['rule_id'].startswith('OCR_') and
        f['rule_id'] != 'PARSING_READY' and f.get('raw_status') in {'pass', 'fail', 'warn', 'skip'}}
    if not selected:
        return None
    questions, rules = [], []
    for rid, finding in selected.items():
        settled = finding.get('status') in {'pass', 'fail', 'not_applicable'}
        mode = 'existing_result_supported' if settled else 'business_condition_satisfied'
        proposition = ("既有规则结论是否有给定证据支持（yes认可原结论，no表示异议）" if settled else
                       "本项业务要求是否满足（yes满足，no不满足）")
        questions.append(Question(rid, f"规则《{finding.get('rule_name', rid)}》：{proposition}。"
            "对照原文、候选、作用范围、规则理由与缺口。缺证据或无法判断回答unknown；不得推定外部核验成功。"))
        rules.append({k: finding.get(k) for k in ('rule_id', 'rule_name', 'status', 'raw_status',
            'why', 'suggestion', 'evidence', 'automation_blocked') } | {'question_mode': mode})
    documents = []
    for doc in task.documents:
        parsing = current_parsing(doc.fields or {})
        documents.append({'doc_code': doc.doc_code, 'type_code': getattr(doc.type_code, 'value', doc.type_code),
            'fields': {k: v for k, v in (doc.fields or {}).items() if not k.startswith('_')},
            'field_decisions': {k: {name: v.get(name) for name in ('suggested_value', 'verification_status',
                'issues', 'scope', 'value_origin')} for k, v in field_decisions(doc).items()},
            'sources': doc.field_sources or {},
            'machine_fields': {k: {
                'evidence': list({json.dumps(e, ensure_ascii=False, sort_keys=True, default=str): e
                    for e in ((a.get('machine') or {}).get('evidence_refs') or []) if isinstance(e, dict)}.values()),
                'candidates': list({json.dumps({name: c.get(name) for name in ('normalized_value', 'raw_value',
                    'scope', 'evidence', 'issues')}, ensure_ascii=False, sort_keys=True, default=str):
                    {name: c.get(name) for name in ('normalized_value', 'raw_value', 'scope', 'evidence', 'issues')}
                    for c in (a.get('machine') or {}).get('candidates') or []
                    if isinstance(c, dict) and not c.get('superseded')}.values())}
                for k, a in (parsing.get('fields') or {}).items()},
            'facility_context': parsing.get('facility_context'), 'document_errors': parsing.get('document_errors')})
    state = json.dumps({'rules': rules, 'documents': documents}, ensure_ascii=False, default=str)
    try:
        output = decide(state, questions, client)
    except Exception as exc:
        output = {'items': {q.id: {'value': None, 'stage': 'human',
            'reason': '批量C1复核失败：' + type(exc).__name__, 'service_error': 'batch_review_error'} for q in questions}}
    output['request_chars'] = len(state)
    for rule in rules:
        rid, mode = rule['rule_id'], rule['question_mode']
        finding, row = selected[rid], output['items'][rid]
        value = row.get('value')
        finding['rule_result_before_c1'] = {k: rule[k] for k in ('raw_status', 'status', 'why', 'automation_blocked')}
        review_status = ('unknown' if value is None else 'agrees' if value else 'disagrees') if mode == 'existing_result_supported' else (
            'unknown' if value is None else 'satisfied' if value else 'not_satisfied')
        finding['c1_review'] = {'status': review_status, 'question_mode': mode, 'value': value,
            'stage': row.get('stage'), 'reason': row.get('reason'), 'trace': row.get('trace', []), 'final_approval': False}
        finding['why'] = (rule.get('why') or '') + f"；C1复核：{review_status}；" + (row.get('reason') or '')
        if mode == 'existing_result_supported':
            if value is False:
                finding['requires_resolution'] = True
                if finding.get('status') != 'fail':
                    finding['status'] = 'needs_review'
        elif value is not None and not finding.get('automation_blocked'):
            finding['status'] = 'pass' if value else 'fail'
            finding['requires_resolution'] = not value
    return output
