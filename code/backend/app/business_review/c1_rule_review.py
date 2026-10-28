"""Bounded all-rule C1 review; schema/ID checks only on result application."""
import json
import re
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from .c1 import Question, decide
from .verifications import field_decisions
from ..parsing.current import current_parsing
from ..parsing.source_context import field_source_context


# These findings split two workbook rows out of the historical goods finding.
# Keep the historical mapping untouched while making the source relationship
# explicit for the new, independently reviewed IDs.
_SOURCE_ALIASES = {
    "SUPPORTING__PURPOSE_COVERAGE": {
        "source_group_id": "SUPPORTING__GOODS_OR_SERVICE", "source_rows": {57},
    },
    "SUPPORTING__GOODS_FOL_PURPOSE": {
        "source_group_id": "SUPPORTING__GOODS_OR_SERVICE", "source_rows": {60},
    },
}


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
    alias = _SOURCE_ALIASES.get(rid)
    if alias:
        source_id = alias["source_group_id"]
        rows = [row for row in _finding_source_rows()
                if row.get("business_group_id") == source_id
                and row.get("source_row") in alias["source_rows"]]
        definition = _checklist_rules().get(source_id)
        if definition and rows:
            subrule_ids = {row["subrule_id"] for row in rows}
            filtered = {**definition, "id": rid,
                        "source_business_group_id": source_id,
                        "source_alias": rid,
                        "sub_rules": [sub for sub in definition.get("sub_rules", [])
                                      if f"{source_id}__{sub['seq']}" in subrule_ids]}
            aliased_rows = [{**_mapping_reference(row), "alias_finding_id": rid}
                            for row in rows]
            return {"status": "mapped", "website_finding_id": rid,
                    "business_group_id": rid, "source_business_group_id": source_id,
                    "mapping_kind": "explicit_business_finding_alias",
                    "mapping_source": "docs/integration/第八套规则到网站finding映射-20261026.json",
                    "mapping_rows": aliased_rows,
                    "source_file": "database/material/checklist_rules.json",
                    "source_definition": filtered}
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
                "mapping_rows": [_mapping_reference(row) for row in _finding_source_rows()
                                 if row.get("business_group_id") == rid],
                "source_definition": definition}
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
            # Compare JSON values, including nested types (True is not 1).
            # The current value already carries an identical working value.
            if json.dumps(fields[key]["working_value"], sort_keys=True, default=str) == json.dumps(
                    value, sort_keys=True, default=str):
                del fields[key]["working_value"]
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


def _sdk_state(base, batch_questions, batch_rules):
    """Project explicit batch field references; retain the full input if unresolved."""
    available_keys = set()
    for document in base.get("documents", []):
        available_keys.update((document.get("fields") or {}).keys())
        available_keys.update((document.get("machine_fields") or {}).keys())
        available_keys.update((document.get("_rule_fields") or {}).keys())

    def tokens(value):
        return set(re.findall(r"[a-z0-9]+", str(value).lower()))

    keys = set()
    for rule in batch_rules:
        rule_tokens = tokens(json.dumps(rule, ensure_ascii=False, default=str))
        referenced = {key for key in available_keys if tokens(key) & rule_tokens}
        # An unresolved rule makes the whole batch use its original context.
        if not referenced:
            return json.dumps({**base, "rules": batch_rules}, ensure_ascii=False, default=str)
        keys.update(referenced)
    if not batch_rules or not keys:
        return json.dumps({**base, "rules": batch_rules}, ensure_ascii=False, default=str)

    documents = []
    commitment_review = any(rule.get('rule_id') == 'DRAWDOWN__COMMITMENT_TEXT'
                            for rule in batch_rules)
    for document in base.get("documents", []):
        field_keys = keys.intersection((document.get("fields") or {}).keys())
        machine_keys = keys.intersection((document.get("machine_fields") or {}).keys())
        rule_field_keys = keys.intersection((document.get("_rule_fields") or {}).keys())
        # The fixed commitment field may be uninstantiated in an older receipt.
        # Keep its authorized original context available to SDK in that case.
        if not field_keys and not machine_keys and not rule_field_keys and not (
                commitment_review and document.get('type_code') == 'DRAWDOWN_INSTRUCTION'):
            continue
        fields = {}
        for key in field_keys:
            value = document["fields"][key]
            decision = (document.get("field_decisions") or {}).get(key) or {}
            fields[key] = {**decision, "value": value,
                           "working_value": decision.get("working_value", value),
                           "verification_status": decision.get("verification_status"),
                           "source": (document.get("sources") or {}).get(key)}
        # Preserve complete source/candidate objects, including extensions and
        # conflicting evidence; projection must not reinterpret business values.
        documents.append({**{key: value for key, value in document.items()
                             if key not in {"fields", "field_decisions", "sources", "machine_fields", "_rule_fields"}},
                          "fields": fields,
                          "_rule_fields": {key: document["_rule_fields"][key] for key in rule_field_keys},
                          "machine_fields": {key: document["machine_fields"][key] for key in machine_keys}})
    return json.dumps({**base, "documents": documents, "rules": batch_rules},
                      ensure_ascii=False, default=str, separators=(",", ":"))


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
        original_definition, transfers = None, []
        if rid == "SUPPORTING__GOODS_OR_SERVICE" and source_definition:
            for alias_id in _SOURCE_ALIASES:
                if alias_id in selected:
                    alias_definition = _source_rule(alias_id).get("source_definition") or {}
                    transfers.extend({"seq": sub["seq"], "finding_id": alias_id}
                                     for sub in alias_definition.get("sub_rules", []))
            if transfers:
                original_definition = source_definition
                source_definition = {**source_definition, "sub_rules": [
                    sub for sub in source_definition["sub_rules"]
                    if sub["seq"] not in {transfer["seq"] for transfer in transfers}]}
        proposition = None
        if rid in {"SUPPORTING__PURPOSE_COVERAGE", "SUPPORTING__GOODS_FOL_PURPOSE"}:
            from .c1_workflow import RULE_PROPOSITIONS
            proposition = RULE_PROPOSITIONS[rid][1]
        question_definition = (("本轮执行业务规则定义：" if transfers else "原始业务规则完整定义：") +
            json.dumps(source_definition, ensure_ascii=False, sort_keys=True)
            if source_definition else "当前 finding 无直接 checklist 来源定义；按以下现有 finding 条件独立初判：" +
            json.dumps({key: finding.get(key) for key in ('rule_name', 'why', 'suggestion')}, ensure_ascii=False))
        if proposition:
            question_definition += "\n现行分题条件：" + proposition
        if rid == 'DRAWDOWN__COMMITMENT_TEXT':
            question_definition += (
                "\n承诺内容是固定字段表既定字段，规范键为commitment；旧来源表达式commitment_text指同一业务内容。"
                "字段空值或RULE_FIELD_NOT_INSTANTIATED不是原件无承诺的证据。"
                "直接结合提款原文source_context及已有字段证据自主查找第2条确认/承诺和后续跨页正文；"
                "不要要求人先填写承诺或先选择关联才能分析。source_context是原文参考，不是标准文本。"
                "仍需核对获准适用的标准承诺文本；缺标准时如实needs_review并说明标准缺口，不能编造标准或认定一致。")
        if transfers:
            question_definition += ("\n本轮执行归属：" + json.dumps(transfers, ensure_ascii=False) +
                "；这些子规则由对应独立finding执行，本项仅执行上述剩余定义。"
                "source_definition_original和source_mapping_rows仅保留原始来源审计，不重复执行移交项；"
                "其余禁止领域、监管法规、行内手册和审批等来源要求仍保留，不因拆分而删除。")
        questions.append(Question(rid, question_definition + f"\n规则《{finding.get('rule_name', rid)}》：独立判断本项业务要求是否满足。"
            "原规则结果是计算输入而非终点；识别输入、单位、主体或条款错误可解释后改判。"
            "输出pass/fail/needs_review/not_applicable；提醒另列，缺BBox和候选冲突不自动等于无法判断。"
            "不得编造原件、金额或外部核验结果。"))
        rules.append({**{k: finding.get(k) for k in ('rule_id', 'rule_name', 'status', 'raw_status',
            'why', 'suggestion', 'evidence', 'automation_blocked')},
            "source_mapping": {k: v for k, v in source_mapping.items() if k not in {"source_definition", "mapping_rows"}},
            "source_mapping_rows": source_mapping.get("mapping_rows", []),
            "source_definition": source_definition,
            **({"source_definition_original": original_definition,
                "source_execution_transfers": transfers} if transfers else {})})
    documents = []
    for doc in task.documents:
        parsing = current_parsing(doc.fields or {})
        documents.append({'doc_code': doc.doc_code, 'type_code': getattr(doc.type_code, 'value', doc.type_code),
            'field_source_context': field_source_context(getattr(doc.type_code, 'value', doc.type_code)),
            'fields': {k: v for k, v in (doc.fields or {}).items() if not k.startswith('_')},
            'field_decisions': {k: {name: v.get(name) for name in ('suggested_value', 'verification_status',
                'issues', 'scope', 'value_origin')} for k, v in field_decisions(doc).items()},
            'sources': doc.field_sources or {},
            # Keep rule projection and parser classification separate: neither
            # is authority to overwrite the other's value/status/absence kind.
            '_rule_fields': (doc.fields or {}).get('_rule_fields') or {},
            'machine_fields': {k: {
                **{name: (a.get('machine') or {})[name] for name in (
                    'value', 'effective_value', 'raw_value', 'suggested_value', 'value_origin',
                    'status', 'verification_status', 'absence_kind', 'required', 'issues',
                    'reason', 'reminder', 'source', 'scope', 'method', 'confidence',
                    'confidence_source', 'selected_candidate_id', 'location_status')
                    if name in (a.get('machine') or {})},
                'evidence': list({json.dumps(e, ensure_ascii=False, sort_keys=True, default=str): e
                    for e in ((a.get('machine') or {}).get('evidence_refs') or []) if isinstance(e, dict)}.values()),
                'candidates': list({json.dumps({name: c.get(name) for name in ('normalized_value', 'raw_value',
                    'scope', 'evidence', 'issues')}, ensure_ascii=False, sort_keys=True, default=str):
                    {name: c.get(name) for name in ('normalized_value', 'raw_value', 'scope', 'evidence', 'issues')}
                    for c in (a.get('machine') or {}).get('candidates') or []
                    if isinstance(c, dict) and not c.get('superseded')}.values())}
                for k, a in (parsing.get('fields') or {}).items()},
            'facility_context': parsing.get('facility_context'), 'document_errors': parsing.get('document_errors')})
        if isinstance(parsing.get('source_context'), dict):
            documents[-1]['source_context'] = deepcopy(parsing['source_context'])
    from .service import input_fingerprint
    base = {'task_id': getattr(task, 'id', None), 'task_version': input_fingerprint(task), 'documents': documents,
            'field_metadata_context': '字段必填性、缺失分类、原因和问题是分析上下文，不是批准闸门。'
                '_rule_fields与machine_fields可能冲突，须保留并结合真实证据自主分析；'
                '不得把unknown自动改为原件不存在，也不得因缺失标签自动判通过。'}
    outputs, all_rows = [], {}
    # Bounded transport batches, never a business-rule whitelist.  Keep the
    # batch small enough for the SDK to finish a structured response before
    # its context compactor spends the output budget; every rule still runs.
    for offset in range(0, len(questions), 3):
        batch_questions, batch_rules = questions[offset:offset+3], rules[offset:offset+3]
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
