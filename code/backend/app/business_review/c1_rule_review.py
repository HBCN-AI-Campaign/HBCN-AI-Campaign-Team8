"""Bounded all-rule C1 review; schema/ID checks only on result application."""
import json
from functools import lru_cache
from pathlib import Path

from .c1 import Question, decide
from .verifications import field_decisions
from ..parsing.current import current_parsing


@lru_cache(maxsize=1)
def _checklist_rules():
    source = Path(__file__).resolve().parents[4] / "database" / "material" / "checklist_rules.json"
    return {rule["id"]: rule for rule in json.loads(source.read_text(encoding="utf-8"))["rules"]}


@lru_cache(maxsize=1)
def _finding_source_rows():
    source = Path(__file__).resolve().parents[4] / "docs" / "integration" / "第八套规则到网站finding映射-20261026.json"
    return json.loads(source.read_text(encoding="utf-8"))["mapping"]


def _mapping_reference(row):
    keys = ("source_workbook", "source_sheet", "source_row", "source_cells", "business_group_id",
            "subrule_id", "source_seq", "must_do", "source_note", "source_logic",
            "website_finding_id", "mapping_note")
    return {key: row[key] for key in keys if key in row}


def _source_rule(rid):
    mapping_rows = [row for row in _finding_source_rows() if row.get("website_finding_id") == rid]
    groups = {row["business_group_id"] for row in mapping_rows}
    if len(groups) == 1:
        source_id = next(iter(groups))
        definition = _checklist_rules().get(source_id)
        if definition:
            subrule_ids = {row["subrule_id"] for row in mapping_rows}
            filtered = {**definition, "sub_rules": [sub for sub in definition.get("sub_rules", [])
                        if f"{source_id}__{sub['seq']}" in subrule_ids]}
            return {"status": "mapped", "website_finding_id": rid, "business_group_id": source_id,
                    "mapping_kind": "mapping_artifact_website_finding_id",
                    "mapping_source": "docs/integration/第八套规则到网站finding映射-20261026.json",
                    "mapping_rows": [_mapping_reference(row) for row in mapping_rows],
                    "source_file": "database/material/checklist_rules.json",
                    "source_definition": filtered}
    definition = _checklist_rules().get(rid)
    if definition:
        return {"status": "mapped", "website_finding_id": rid, "business_group_id": rid,
                "mapping_kind": "exact_rule_id_without_historical_website_row",
                "mapping_source": "database/material/checklist_rules.json",
                "source_file": "database/material/checklist_rules.json",
                "mapping_rows": [], "source_definition": definition}
    routed_elsewhere = [row for row in _finding_source_rows() if row.get("business_group_id") == rid]
    reason = (f"Checklist source group is mapped by the baseline artifact to {sorted(groups)}; "
              "this website finding has no direct source subrule mapping. Keep its current finding conditions for C1, without reassigning source rows.") if routed_elsewhere else (
              "该 finding 是专项服务、解析/适用性 gate 或新增规则，原 checklist_rules.json 无同义来源组；保留现有 finding 条件供 C1 初判，不推造 checklist 条件。")
    return {"status": "unmapped", "website_finding_id": rid, "business_group_id": None,
            "mapping_kind": "no_direct_checklist_group",
            "mapping_source": "docs/integration/第八套规则到网站finding映射-20261026.json",
            "source_file": "database/material/checklist_rules.json",
            "mapping_rows": [], "reason": reason}


def _jev_state(base, batch_questions):
    """Keep Jev's first-pass context compact; SDK fallback keeps full ``state``."""
    documents = []
    for document in base["documents"]:
        fields = {}
        for key, value in (document.get("fields") or {}).items():
            decision = (document.get("field_decisions") or {}).get(key) or {}
            fields[key] = {
                "value": value,
                "working_value": decision.get("working_value", value),
                "verification_status": decision.get("verification_status"),
                "issues": decision.get("issues") or [],
                "source": (document.get("sources") or {}).get(key),
            }
        machine_fields = {}
        for key, machine in (document.get("machine_fields") or {}).items():
            if not isinstance(machine, dict):
                continue
            evidence = []
            for item in machine.get("evidence") or machine.get("evidence_refs") or []:
                if isinstance(item, dict):
                    evidence.append({name: item.get(name) for name in ("ref", "page", "bbox")
                                     if item.get(name) is not None})
            candidates = []
            for item in machine.get("candidates") or []:
                if isinstance(item, dict):
                    candidates.append({name: item.get(name) for name in
                        ("raw_value", "normalized_value", "scope", "issues") if item.get(name) is not None})
            machine_fields[key] = {name: machine.get(name) for name in
                ("value", "effective_value", "value_origin", "verification_status", "issues")
                if machine.get(name) is not None}
            machine_fields[key].update(evidence=evidence, candidates=candidates)
        documents.append({"doc_code": document.get("doc_code"),
            "type_code": document.get("type_code"), "fields": fields,
            "machine_fields": machine_fields,
            "document_errors": document.get("document_errors") or []})
    return json.dumps({"task_id": base.get("task_id"), "task_version": base.get("task_version"),
        "rule_ids": [q.id for q in batch_questions],
        "documents": documents}, ensure_ascii=False, default=str, separators=(",", ":"))


_SDK_FIELD_GROUPS = {
    "borrower": {"borrower", "borrowers", "borrower_allocations"},
    "currency": {"currency", "allowed_currencies", "utilization_currency", "facility_currency"},
    "amount": {"amount", "facility_amount", "facility_limits", "borrower_allocations"},
    "branch": {"lender_branch", "branch"},
    "tranche": {"tranche", "tranches"},
    "purpose": {"purpose", "facility_terms", "term"},
    "facility": {"facility", "facility_terms", "facility_limits", "borrower_allocations"},
}
_SDK_B1_RULE_IDS = {
    "FACILITY_APPLICABILITY",
    "DRAWDOWN_VS_FACILITY_LETTER__CURRENCY",
    "DRAWDOWN_VS_FACILITY_LETTER__AMOUNT",
    "DRAWDOWN_VS_FACILITY_LETTER__BRANCH",
    "DRAWDOWN_VS_FACILITY_LETTER__TRANCHE",
    "DRAWDOWN_VS_FACILITY_LETTER__PURPOSE",
}


def _sdk_state(base, batch_questions, batch_rules):
    """Build a bounded SDK context while retaining reviewable source evidence."""
    if not batch_rules or any(rule.get("rule_id") not in _SDK_B1_RULE_IDS for rule in batch_rules):
        return json.dumps({**base, "rules": batch_rules}, ensure_ascii=False, default=str)
    ids = " ".join(q.id.lower() for q in batch_questions)
    groups = {group for group in _SDK_FIELD_GROUPS if group in ids}
    # Applicability is the join itself, so retain the join dimensions explicitly.
    if any("applicability" in q.id.lower() for q in batch_questions):
        groups.update({"borrower", "currency", "amount", "facility"})
    keys = set().union(*(_SDK_FIELD_GROUPS[group] for group in groups)) if groups else set()
    type_codes = {"FACILITY_LETTER", "DRAWDOWN_INSTRUCTION"}
    rule_ids = " ".join(str(rule.get("rule_id", "")).lower() for rule in batch_rules)
    # Transaction documents are included only when this batch's rules name them;
    # amount/currency groups alone do not justify carrying unrelated documents.
    if "payment" in rule_ids:
        type_codes.add("PAYMENT_INSTRUCTION")
    if any(token in rule_ids for token in ("contract", "goods", "customs", "proforma")):
        type_codes.update({"COMMERCIAL_CONTRACT", "PROFORMA_INVOICE", "CUSTOMS_DECLARATION"})

    documents = []
    for document in base["documents"]:
        if document.get("type_code") not in type_codes:
            continue
        fields, machine_fields = {}, {}
        for key, value in (document.get("fields") or {}).items():
            if key not in keys:
                continue
            decision = (document.get("field_decisions") or {}).get(key) or {}
            fields[key] = {name: value for name, value in (
                ("value", value), ("working_value", decision.get("working_value", value)),
                ("verification_status", decision.get("verification_status")),
                ("value_origin", decision.get("value_origin")),
                ("scope", decision.get("scope")),
                ("issues", decision.get("issues") or []),
                ("source", (document.get("sources") or {}).get(key)),
            ) if value is not None or name in {"verification_status", "issues", "source"}}
        for key, machine in (document.get("machine_fields") or {}).items():
            if key not in keys or not isinstance(machine, dict):
                continue
            evidence = []
            for item in machine.get("evidence") or machine.get("evidence_refs") or []:
                if isinstance(item, dict):
                    evidence.append({name: item.get(name) for name in
                                     ("ref", "page", "bbox", "text") if item.get(name) is not None})
            candidates = []
            for item in machine.get("candidates") or []:
                if isinstance(item, dict):
                    candidates.append({name: item.get(name) for name in
                                       ("raw_value", "normalized_value", "scope", "issues", "evidence")
                                       if item.get(name) is not None})
            machine_fields[key] = {name: machine.get(name) for name in
                                   ("value", "effective_value", "value_origin", "verification_status", "issues")
                                   if machine.get(name) is not None}
            machine_fields[key].update(evidence=evidence, candidates=candidates)
        documents.append({"doc_code": document.get("doc_code"), "type_code": document.get("type_code"),
                          "fields": fields, "machine_fields": machine_fields,
                          "facility_context": {name: value for name, value in
                              (document.get("facility_context") or {}).items()
                              if name in {"status", "selected_borrower_id", "selected_allocation_id",
                                          "association_method", "facility", "borrower", "comparison", "scope"}},
                          "document_errors": document.get("document_errors") or []})
    return json.dumps({"task_id": base.get("task_id"), "task_version": base.get("task_version"),
                       "documents": documents, "rules": batch_rules}, ensure_ascii=False,
                      default=str, separators=(",", ":"))


def review_rules(task, findings, client):
    from .c1_workflow import node_type
    selected = {f['rule_id']: f for f in findings if
        f.get('tier') != 'parse_quality' and node_type(f['rule_id']) == 'business_c1'}
    if not selected:
        return None
    questions, rules = [], []
    for rid, finding in selected.items():
        source_mapping = _source_rule(rid)
        source_definition = source_mapping.get("source_definition")
        question_definition = ("原始业务规则完整定义：" + json.dumps(source_definition, ensure_ascii=False, sort_keys=True)
            if source_definition else "当前 finding 无直接 checklist 来源定义；按以下现有 finding 条件独立初判：" +
            json.dumps({key: finding.get(key) for key in ('rule_name', 'why', 'suggestion')}, ensure_ascii=False))
        questions.append(Question(rid, question_definition + f"\n规则《{finding.get('rule_name', rid)}》：独立判断本项业务要求是否满足。"
            "原规则结果是计算输入而非终点；识别输入、单位、主体或条款错误可解释后改判。"
            "输出pass/fail/needs_review/not_applicable；提醒另列，缺BBox和候选冲突不自动等于无法判断。"
            "不得编造原件、金额或外部核验结果。"))
        rules.append({**{k: finding.get(k) for k in ('rule_id', 'rule_name', 'status', 'raw_status',
            'why', 'suggestion', 'evidence', 'automation_blocked')},
            "source_mapping": {k: v for k, v in source_mapping.items() if k not in {"source_definition", "mapping_rows"}},
            "source_mapping_rows": source_mapping.get("mapping_rows", []),
            "source_definition": source_definition})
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
        jev_state = _jev_state(base, batch_questions)
        sdk_state = _sdk_state(base, batch_questions, batch_rules)
        try:
            output = decide(state, batch_questions, client, jev_state=jev_state, sdk_state=sdk_state)
        except Exception as exc:
            output = {'items': {q.id: {'value': None, 'status': 'needs_review', 'stage': 'sdk',
                'reason': 'C1批次失败：' + type(exc).__name__, 'trace': [], 'route': 'llm_fallback'} for q in batch_questions}}
        output['request_chars'] = len(state)
        output['jev_request_chars'] = len(jev_state)
        output['sdk_request_chars'] = output.get('sdk_request_chars', len(sdk_state))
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
