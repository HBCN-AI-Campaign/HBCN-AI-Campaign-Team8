"""Bounded all-rule C1 review; schema/ID checks only on result application."""
import json

from .c1 import Question, decide
from .verifications import field_decisions
from ..parsing.current import current_parsing


def review_rules(task, findings, client):
    from .c1_workflow import RULE_PROPOSITIONS
    from ..rule_engine.rule_meta import get_rule_meta
    selected = {f['rule_id']: f for f in findings if
        f.get('tier') != 'parse_quality' and not f['rule_id'].startswith('OCR_') and
        f['rule_id'] != 'PARSING_READY'}
    if not selected:
        return None
    questions, rules = [], []
    for rid, finding in selected.items():
        meta = get_rule_meta(rid) or {}
        definition = RULE_PROPOSITIONS.get(rid, ({}, meta.get('rule_text') or finding.get('suggestion') or ''))[1]
        questions.append(Question(rid, definition + f" 规则《{finding.get('rule_name', rid)}》：独立判断本项业务要求是否满足。"
            "原规则结果是计算输入而非终点；识别输入、单位、主体或条款错误可解释后改判。"
            "输出pass/fail/needs_review/not_applicable；提醒另列，缺BBox和候选冲突不自动等于无法判断。"
            "不得编造原件、金额或外部核验结果。"))
        rules.append({k: finding.get(k) for k in ('rule_id', 'rule_name', 'status', 'raw_status',
            'why', 'suggestion', 'evidence', 'automation_blocked')})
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
    from .service import input_fingerprint
    base = {'task_id': getattr(task, 'id', None), 'task_version': input_fingerprint(task), 'documents': documents}
    outputs, all_rows = [], {}
    # Bounded transport batches, never a business-rule whitelist.
    for offset in range(0, len(questions), 6):
        batch_questions, batch_rules = questions[offset:offset+6], rules[offset:offset+6]
        state = json.dumps({**base, 'rules': batch_rules}, ensure_ascii=False, default=str)
        try:
            output = decide(state, batch_questions, client)
        except Exception as exc:
            output = {'items': {q.id: {'value': None, 'status': 'needs_review', 'stage': 'sdk',
                'reason': 'C1批次失败：' + type(exc).__name__, 'trace': [], 'route': 'llm_fallback'} for q in batch_questions}}
        output['request_chars'] = len(state)
        outputs.append(output)
        all_rows.update(output['items'])
    current_version = input_fingerprint(task)
    for rule in rules:
        rid = rule['rule_id']
        finding = selected[rid]
        row = all_rows.get(rid) or {'status': 'needs_review', 'reason': 'C1缺少该ID结果'}
        if current_version != base['task_version']:
            row = {'status': 'needs_review', 'reason': '输入版本已变化，旧AI结果未应用',
                   'route': 'stale_input', 'trace': row.get('trace') or []}
            all_rows[rid] = row
        status = row.get('status', 'needs_review')
        finding['rule_result_before_c1'] = {k: rule[k] for k in ('raw_status', 'status', 'why', 'automation_blocked')}
        finding['c1_review'] = {**row, 'final_approval': False}
        finding['hard_rule_difference'] = rule.get('raw_status') == 'fail' and status in {'pass', 'not_applicable'}
        finding.update(status=status, confidence=row.get('confidence'), reason=row.get('reason'),
            reminder=row.get('reminder') or [], evidence_refs=row.get('evidence_refs') or [],
            route=row.get('route'), model_trace=row.get('trace') or [],
            requires_resolution=status in {'fail', 'needs_review'}, automation_blocked=False)
        finding['why'] = row.get('reason') or 'C1未决'
        finding['initial_review_basis'] = {'kind': 'c1_initial_review', 'task_version': base['task_version'],
                                          'stage': row.get('stage'), 'final_approval': False}
        finding['c1'] = {'items': {rid: row}, 'version': outputs[0].get('version')}
        finding['tier'] = 'c1_initial_review'
    return {'items': all_rows, 'batches': outputs, 'request_chars': sum(o['request_chars'] for o in outputs)}
