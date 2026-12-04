"""SDK working associations, scoped calculations and audit in the existing run.

No table, human gate or independent semantic judge. A model's working edge is
not independently verified provenance; its uncertainty travels into each review.
"""
from copy import deepcopy
import hashlib
import json

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

VERSION = 'payment-material-groups/2'
SUPPORT = {'COMMERCIAL_CONTRACT', 'COMMERCIAL_ORDER', 'PROFORMA_INVOICE',
           'WAYBILL', 'CUSTOMS_DECLARATION'}
FIELDS = {'contract_no', 'order_no', 'invoice_no', 'proforma_invoice_no',
          'bill_of_lading_no', 'buyer', 'seller', 'payee', 'remitter_name',
          'amount', 'currency', 'quantity', 'quantity_unit', 'goods_or_service',
          'purpose', 'transaction_remark', 'payment_account', 'payee_account',
          'borrower', 'date', 'drawdown_date', 'payment_date', 'application_date',
          'debit_date', 'shipment_date'}
INSTRUCTION = (
    '按每份支付指令自主识别交易材料关系，不执行业务合规判断，不按文件顺序选第一合同。'
    '结合编号、附言、订单/发票/提单引用、主体、币种和金额追踪引用链；重复候选不能仅靠同主体同金额消歧。'
    '允许一对多及材料共享，不虚构分摊，不靠只挑同号材料掩盖错号或未匹配引用。'
    '结合field_decisions、_rule_fields、候选和实际原文自主判断日期、账号归属、计量单位等疑虑是否实质影响每条边。'
    '疑虑不影响归属且证据足够可直接给supported工作关联；影响消歧才给uncertain，不因任一未核实字段统一拒绝。'
    '每条reason简述支持、具体疑虑及其影响；不能只在组层待核，却在边理由无条件称日期、账号或单位已一致。'
    '字段读数、工作推断与原件独立核实分开，不把候选解释升级为已证实事实。'
    'value返回{relations:[{kind,from_doc_id,to_doc_id,association_status,reason,evidence_refs}],'
    'unmatched_references:[字符串]}。kind为payment_drawdown/payment_contract/payment_support/'
    'material_contract/material_reference；from_doc_id/to_doc_id必须填documents[].doc_id的整数，'
    '不要填doc_code字符串。端点只能是本任务真实doc_id。association_status为supported（有依据的工作关联）'
    '或uncertain（不能消歧的候选），无依据不强连。先列本PI直接关系，支持材料可用material_contract串联。'
    '角色严格为：payment_drawdown=本PI→提款指令；payment_contract=本PI→商业合同；'
    'payment_support=本PI→订单/发票/运单/报关单；material_contract=订单/发票/运单/报关单→商业合同。'
    'material_reference=支持材料→另一支持材料，适用于发票→订单、运单→报关等真实引用链，'
    '两端均可为合同/订单/发票/运单/报关，不能是同一文档；保留具体引用类型、理由与两端原文。'
    '不冒用material_contract连接非合同终点。'
    'NA/N/A/空栏是未提供引用，不是一个真实编号，也不应当作未匹配引用；仍说明缺少明示编号的推断限制。'
    '单笔PI金额与提款总额差异不妨碍识别关系，但不得据此认定支付加总覆盖已满足或两者无需比较。'
    '嵌套evidence_refs可引用关系两端的实际原文，'
    '顶层evidence_refs只引用本PI。保留未关联材料，不因仅有一份合同就宣称对应已证实。'
)


class Relation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['payment_drawdown', 'payment_contract', 'payment_support', 'material_contract', 'material_reference']
    from_doc_id: int = Field(strict=True, gt=0)
    to_doc_id: int = Field(strict=True, gt=0)
    association_status: Literal['supported', 'uncertain']
    reason: str
    evidence_refs: list[dict] = Field(default_factory=list)


class GroupValue(BaseModel):
    model_config = ConfigDict(extra='forbid')
    relations: list[dict] = Field(default_factory=list)
    unmatched_references: list[str] = Field(default_factory=list)


def document_summary(doc):
    from ..parsing.current import current_parsing
    from .verifications import effective_rule_projection, field_decisions
    projection = {k: deepcopy(v) for k, v in effective_rule_projection(doc).items() if k in FIELDS}
    decisions = {k: deepcopy(v) for k, v in field_decisions(doc).items() if k in FIELDS}
    fields = {k: v for k, v in (doc.fields or {}).items() if k in FIELDS}
    for key, row in projection.items():
        if key in FIELDS and row.get('source_field_keys') and 'value' in row:
            fields[key] = row['value']
    for key, row in decisions.items():
        if key in FIELDS:
            fields[key] = row['working_value']
    parsing = current_parsing(doc.fields or {})
    evidence, catalog = {}, {}
    def collect(value):
        if isinstance(value, dict):
            if isinstance(value.get('text'), str):
                excerpt = {k: value[k] for k in ('text', 'page', 'bbox', 'block_id', 'method',
                            'text_origin') if k in value}
                catalog[json.dumps(excerpt, sort_keys=True, ensure_ascii=False)] = excerpt
            for child in value.values():
                if isinstance(child, (dict, list)):
                    collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)
    for key, row in (parsing.get('fields') or {}).items():
        if key in FIELDS:
            machine = row.get('machine') or {}
            # Keep reported quotes and original OCR evidence distinct.
            evidence[key] = {'verification_status': machine.get('verification_status'),
                'alternative_readings': [{k: c[k] for k in ('value', 'raw_value', 'issues', 'method')
                    if k in c} for c in machine.get('candidates') or []]}
            collect({k: machine[k] for k in ('evidence_refs', 'candidates', 'sources') if k in machine})
    visual_context = {}
    if parsing.get('visual_observations') or ((doc.fields or {}).get('_parsing') or {}).get('visual_observations'):
        from .c1_evidence import authorized_source_context
        context = authorized_source_context(doc)
        if context.get('visual_observations'):
            visual_context = {'source_context': {
                'source_sha256': context['source_sha256'],
                'visual_observations': deepcopy(context['visual_observations'])}}
    return {'doc_id': doc.id, 'doc_code': doc.doc_code,
            'type_code': getattr(doc.type_code, 'value', doc.type_code),
            'parse_run_id': parsing.get('run_id'), 'original_sha256': parsing.get('source_sha256'),
            'fields': fields, 'field_decisions': decisions, '_rule_fields': projection,
            'machine_evidence': evidence, 'source_catalog': list(catalog.values()),
            **visual_context,
            'sources': {k: v for k, v in (doc.field_sources or {}).items() if k in FIELDS}}


def association_payload(task):
    from .review_configuration import read_config
    privacy = {'privacy_enabled': True} if read_config(task)['privacy_enabled'] else {}
    docs = [document_summary(d) for d in sorted(task.documents, key=lambda d: d.doc_code)
            if getattr(d.type_code, 'value', d.type_code) in SUPPORT | {
                'PAYMENT_INSTRUCTION', 'DRAWDOWN_INSTRUCTION'}]
    return {**privacy, 'task_id': getattr(task, 'id', None), 'documents': docs, 'instruction': INSTRUCTION,
            'items': [{'id': d['doc_code'], 'doc_code': d['doc_code'],
                       'definition': INSTRUCTION} for d in docs
                      if d['type_code'] == 'PAYMENT_INSTRUCTION']}


def _supported_document_ids(group):
    """Only supported paths rooted in this PI establish a working assignment."""
    selected = {group['payment_doc_id']} if group.get('payment_doc_id') is not None else set()
    changed = True
    while changed:
        before = set(selected)
        for edge in group['relations']:
            ends = {edge['from_doc_id'], edge['to_doc_id']}
            if edge['association_status'] == 'supported' and ends.intersection(selected):
                selected.update(ends)
        changed = before != selected
    return selected


def _unassigned_document_ids(documents, groups):
    assigned = set().union(*(_supported_document_ids(g) for g in groups))
    return sorted(d['doc_id'] for d in documents
                  if d['type_code'] in SUPPORT and d['doc_id'] not in assigned)


def maker_material_basis(task, group):
    """Bind a choice to originals, not mutable OCR working values or sources."""
    selected = _supported_document_ids(group)
    rows = []
    for doc in task.documents:
        if doc.id in selected:
            rows.append({'doc_id': doc.id, 'type_code': getattr(doc.type_code, 'value', doc.type_code),
                         'pdf_file': getattr(doc, 'pdf_file', None)})
    if {row['doc_id'] for row in rows} != selected:
        return None
    return sorted(rows, key=lambda row: row['doc_id'])


def _saved_maker_groups(task, saved, previous_run=None):
    if not isinstance(saved, dict) or saved.get('status') not in {
            'awaiting_confirmation', 'confirmed', 'saved', 'reviewing'}:
        return {}
    groups = {}
    prior = ((getattr(previous_run, 'decision_model', None) or {}).get('transaction_groups') or {})
    previous_groups = {g.get('payment_doc_id'): g for g in prior.get('groups') or []
                       if g.get('association_source') == 'maker'}
    for group in (saved.get('receipt') or {}).get('groups') or []:
        if group.get('association_source') != 'maker':
            continue
        current = maker_material_basis(task, group)
        original = group.get('maker_material_basis')
        previous = previous_groups.get(group.get('payment_doc_id'))
        if (original is None and previous is not None
                and _supported_document_ids(previous) == _supported_document_ids(group)):
            original = previous.get('maker_material_basis')
        # Old pending doc_codes also include field refreshes, so they cannot
        # establish that an original changed. Existing IDs remain the legacy
        # selection; bind their current originals for subsequent reuse.
        if current is not None and (original is None or original == current):
            selected = deepcopy(group)
            selected['maker_material_basis'] = current
            groups[group['payment_doc_id']] = selected
    return groups


def _relation_document_ids(raw_relation, documents):
    """Resolve exact authorized document codes without inferring a relationship."""
    if not isinstance(raw_relation, dict):
        return raw_relation, None
    normalized = deepcopy(raw_relation)
    resolved = {}
    for key in ('from_doc_id', 'to_doc_id'):
        reported = normalized.get(key)
        if not isinstance(reported, str):
            continue
        matches = [doc for doc in documents if doc['doc_code'] == reported]
        if len(matches) == 1:
            normalized[key] = matches[0]['doc_id']
            resolved[key] = {'reported': reported, 'doc_id': matches[0]['doc_id']}
    return normalized, resolved or None


def restore_legacy_relation_ids(receipt, documents):
    """Recover exact document-code identities rejected by the old numeric DTO.

    Preserve model status and all original rejected input; never infer an edge.
    """
    output = deepcopy(receipt)
    by_id = {doc['doc_id']: doc for doc in documents}
    by_code = {doc['doc_code']: doc for doc in documents}
    roles = {'payment_drawdown': ({'PAYMENT_INSTRUCTION'}, {'DRAWDOWN_INSTRUCTION'}),
             'payment_contract': ({'PAYMENT_INSTRUCTION'}, {'COMMERCIAL_CONTRACT'}),
             'payment_support': ({'PAYMENT_INSTRUCTION'}, SUPPORT - {'COMMERCIAL_CONTRACT'}),
             'material_contract': (SUPPORT - {'COMMERCIAL_CONTRACT'}, {'COMMERCIAL_CONTRACT'}),
             'material_reference': (SUPPORT, SUPPORT)}
    for group in output.get('groups') or []:
        if group.get('association_source') == 'maker':
            continue
        for rejected in group.get('invalid_relations') or []:
            if rejected.get('error') != 'invalid_relation_schema':
                continue
            raw = rejected.get('raw_relation')
            normalized, resolved = _relation_document_ids(raw, documents)
            if not resolved:
                continue
            try:
                relation = Relation.model_validate(normalized)
            except (ValueError, TypeError):
                continue
            left, right = by_id.get(relation.from_doc_id), by_id.get(relation.to_doc_id)
            allowed_left, allowed_right = roles[relation.kind]
            if (not left or not right or left['doc_id'] == right['doc_id']
                    or left['type_code'] not in allowed_left or right['type_code'] not in allowed_right
                    or (relation.kind.startswith('payment_') and left['doc_id'] != group.get('payment_doc_id'))):
                continue
            if any(ref.get('doc_code') not in by_code or
                   ('doc_id' in ref and ref['doc_id'] != by_code[ref['doc_code']]['doc_id'])
                   for ref in relation.evidence_refs):
                continue
            edge = relation.model_dump()
            if edge not in group.setdefault('relations', []):
                group['relations'].append(edge)
                group.setdefault('relation_identity_resolutions', []).append({
                    'method': 'exact_authorized_doc_code', 'raw_relation': deepcopy(raw),
                    'resolved_endpoints': resolved})
    output['unassigned_document_ids'] = _unassigned_document_ids(documents, output.get('groups') or [])
    return output


def resolve_groups(task, *, run_models, previous_run=None):
    from ..assistant_business import run_business_analysis
    payload = association_payload(task)
    basis = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
        default=str).encode()).hexdigest()
    receipt = {'version': VERSION, 'input_basis': basis, 'groups': [], 'model_trace': [],
               'execution_status': 'not_run',
               'unassigned_document_ids': _unassigned_document_ids(payload['documents'], [])}
    saved = getattr(task, 'association_data', None)
    maker_groups = _saved_maker_groups(task, saved, previous_run)
    payment_ids = {d['doc_id'] for d in payload['documents'] if d['type_code'] == 'PAYMENT_INSTRUCTION'}
    if maker_groups and set(maker_groups) == payment_ids:
        receipt.update(groups=list(maker_groups.values()), execution_status='completed',
                       unassigned_document_ids=_unassigned_document_ids(payload['documents'], maker_groups.values()))
        return receipt
    saved_groups = ((saved or {}).get('receipt') or {}).get('groups') or []
    invalid_maker = any(g.get('association_source') == 'maker' and g.get('payment_doc_id') not in maker_groups
                        for g in saved_groups)
    if (not invalid_maker and isinstance(saved, dict) and saved.get('input_basis') == basis
            and isinstance(saved.get('receipt'), dict)
            and saved.get('status') in {'awaiting_confirmation', 'confirmed', 'saved', 'reviewing'}):
        return restore_legacy_relation_ids(saved['receipt'], payload['documents'])
    if not payload['items']:
        if any(d['type_code'] in SUPPORT for d in payload['documents']):
            receipt['groups'] = [{'scope_id': 'unassigned:trade-materials',
                'payment_doc_id': None, 'relations': [], 'unmatched_references': [],
                'value_origin': 'unknown', 'verification_status': 'missing',
                'reason': '未提供支付指令，贸易材料归属未确定；保留全部材料逐项继续审核，不取首合同。',
                'reminder': [], 'evidence_refs': [], 'source_verification': 'not_independently_verified'}]
        return receipt
    old = ((getattr(previous_run, 'decision_model', None) or {}).get('transaction_groups') or {})
    if not maker_groups and not invalid_maker and old.get('version') == VERSION and old.get('input_basis') == basis and old.get('execution_status') == 'completed':
        return {**restore_legacy_relation_ids(old, payload['documents']), 'reused_from_run_id': previous_run.id}
    if not run_models:
        receipt['groups'] = [{'scope_id': 'payment:' + d['doc_code'],
            'payment_doc_id': d['doc_id'], 'relations': [], 'unmatched_references': [],
            'value_origin': 'unknown', 'verification_status': 'missing',
            'reason': '本轮未执行材料关联，无可复用的同版本关系',
            'reminder': [], 'evidence_refs': [], 'source_verification': 'not_independently_verified'}
            for d in payload['documents'] if d['type_code'] == 'PAYMENT_INSTRUCTION']
        receipt['groups'] = [maker_groups.get(g['payment_doc_id'], g) for g in receipt['groups']]
        receipt['unassigned_document_ids'] = _unassigned_document_ids(payload['documents'], receipt['groups'])
        return receipt
    try:
        result = run_business_analysis('field_resolution', payload)
    except Exception as exc:
        result = {'items': [], 'error': type(exc).__name__}
    receipt.update(execution_status='failed' if result.get('error') else 'completed',
                   error=result.get('error'), model_trace=result.get('model_trace') or [])
    by_id = {d['doc_id']: d for d in payload['documents']}
    for item in payload['items']:
        rows = [r for r in result.get('items') or [] if r.get('id') == item['id']]
        row = rows[0] if len(rows) == 1 else {}
        pi = next(d for d in payload['documents'] if d['doc_code'] == item['id'])
        group = {'scope_id': 'payment:' + pi['doc_code'], 'payment_doc_id': pi['doc_id'],
                 'value_origin': 'ai', 'verification_status': row.get('verification_status', 'missing'),
                 'reason': row.get('reason', 'SDK未返回该支付指令关联'),
                 'reminder': row.get('reminder') or [], 'evidence_refs': row.get('evidence_refs') or [],
                 'relations': [], 'unmatched_references': [], 'source_verification': 'not_independently_verified'}
        try:
            value = GroupValue.model_validate(row.get('value'))
            for raw_relation in value.relations:
                relation_input, identity_resolution = _relation_document_ids(raw_relation, payload['documents'])
                try:
                    relation = Relation.model_validate(relation_input)
                except (ValueError, TypeError):
                    group.setdefault('invalid_relations', []).append({
                        'error': 'invalid_relation_schema', 'raw_relation': deepcopy(raw_relation)})
                    continue
                left, right = by_id.get(relation.from_doc_id), by_id.get(relation.to_doc_id)
                roles = {'payment_drawdown': ({'PAYMENT_INSTRUCTION'}, {'DRAWDOWN_INSTRUCTION'}),
                         'payment_contract': ({'PAYMENT_INSTRUCTION'}, {'COMMERCIAL_CONTRACT'}),
                         'payment_support': ({'PAYMENT_INSTRUCTION'}, SUPPORT - {'COMMERCIAL_CONTRACT'}),
                         'material_contract': (SUPPORT - {'COMMERCIAL_CONTRACT'}, {'COMMERCIAL_CONTRACT'}),
                         'material_reference': (SUPPORT, SUPPORT)}
                allowed_left, allowed_right = roles[relation.kind]
                invalid_endpoint = (not left or not right or relation.from_doc_id == relation.to_doc_id or
                        left['type_code'] not in allowed_left or
                        right['type_code'] not in allowed_right or
                        (relation.kind.startswith('payment_') and left['doc_id'] != pi['doc_id']))
                # Validate ownership, not the semantic truth of this AI edge.
                by_code = {d['doc_code']: d for d in by_id.values()}
                invalid_source = False
                for ref in relation.evidence_refs:
                    source_doc = by_code.get(ref.get('doc_code'))
                    if source_doc is None or ('doc_id' in ref and ref['doc_id'] != source_doc['doc_id']):
                        invalid_source = True
                if invalid_endpoint or invalid_source:
                    group.setdefault('invalid_relations', []).append({
                        'error': 'invalid_relation_endpoint' if invalid_endpoint else 'invalid_relation_source_document',
                        'raw_relation': relation.model_dump()})
                else:
                    group['relations'].append(relation.model_dump())
                    if identity_resolution:
                        group.setdefault('relation_identity_resolutions', []).append({
                            'method': 'exact_authorized_doc_code',
                            'raw_relation': deepcopy(raw_relation),
                            'resolved_endpoints': identity_resolution})
            group['unmatched_references'] = value.unmatched_references
            if group.get('invalid_relations'):
                receipt['execution_status'] = 'incomplete'
            from .c1 import _annotate_evidence_refs
            evidence_docs = [{**d, 'source_context': {
                                **d.get('source_context', {}), 'blocks': d['source_catalog']}}
                             for d in by_id.values()]
            for relation in group['relations']:
                relation['evidence_refs'] = _annotate_evidence_refs(
                    relation['evidence_refs'], evidence_docs)
        except (ValueError, TypeError) as exc:
            group.update(verification_status='missing', technical_error=type(exc).__name__,
                         raw_result=deepcopy(row))
            receipt['execution_status'] = 'incomplete'
        receipt['groups'].append(group)
    # Failed inference still produces an explicit unresolved group, not a stop.
    receipt['unassigned_document_ids'] = _unassigned_document_ids(
        payload['documents'], receipt['groups'])
    if maker_groups:
        receipt['groups'] = [maker_groups.get(group.get('payment_doc_id'), group)
                             for group in receipt['groups']]
        receipt['unassigned_document_ids'] = _unassigned_document_ids(payload['documents'], receipt['groups'])
    return receipt


def scope_findings(task, findings, receipt, *, rule_snapshot=None):
    """Create payment instances for rules whose declared inputs use trade support."""
    from .c1_rule_review import _source_rule
    from .service import _finding
    from ..rule_engine.runner import build_bundle, disabled_rule_result
    from ..rule_engine.base import RULES, RuleResult, Status
    registry = {r.id: r for r in RULES}
    docs = {d.id: d for d in task.documents}
    scoped = []
    for finding in findings:
        definition = _source_rule(finding['rule_id']).get('source_definition') or {}
        types = set(definition.get('docs') or [])
        for sub in definition.get('sub_rules') or []:
            types.update(sub.get('docs') or [])
        if not types.intersection(SUPPORT) or not receipt['groups']:
            scoped.append(finding)
            continue
        for group in receipt['groups']:
            selected = _supported_document_ids(group)
            candidates = set()
            # Each response belongs to ONE PI. Traverse its supported edges in
            # both directions; uncertain edges never become supported by reachability.
            for edge in group['relations']:
                if edge['association_status'] == 'uncertain':
                    candidates.update({edge['from_doc_id'], edge['to_doc_id']} - selected)
            # Shared facility facts remain context, never an invented payment link.
            shared = {i for i, d in docs.items() if getattr(d.type_code, 'value', d.type_code) == 'FACILITY_LETTER'}
            relevant_candidates = {i for i in candidates if getattr(docs[i].type_code, 'value', docs[i].type_code) in types}
            maker_selected = group.get('association_source') == 'maker'
            ambiguous = not maker_selected and bool(relevant_candidates or group.get('unmatched_references') or group.get('invalid_relations') or
                group.get('technical_error') or not selected.intersection(
                {i for i, d in docs.items() if getattr(d.type_code, 'value', d.type_code) in SUPPORT}))
            visible = selected | shared if maker_selected else selected | candidates | shared
            if ambiguous:
                # All alternatives stay available; no first-contract fallback.
                visible |= {i for i, d in docs.items() if getattr(d.type_code, 'value', d.type_code) in SUPPORT}
            document_ids = sorted(visible)
            scope = {**deepcopy(group), 'document_ids': document_ids,
                     'unassigned_document_ids': receipt.get('unassigned_document_ids') or [],
                     'association_input_basis': receipt['input_basis'],
                     'association_state': 'needs_review' if ambiguous else 'working',
                     'instruction': '这是AI工作关联，非独立核实。逐关系核对支持与反证；不能仅凭分组判通过。'
                         '未匹配/矛盾引用不能消失，须逐题说明这些引用是否影响当前比较及原因。'
                         '关联疑虑影响本题时保留needs_review及missing_evidence；'
                         '能独立判断的项目继续。其他组材料只可用于核对归属，不自动并入本组。'}
            if maker_selected:
                scope['instruction'] = ('这是经办人选定的材料比较范围；仅比较本组材料及共享授信/提款上下文。'
                    '人工选择不证明主体、金额、编号或条款一致，仍逐项审核本组真实矛盾。'
                    '其他组材料只能用于核对归属，不得用于本组金额、收款人或条款的实质比较。')
            instance = deepcopy(finding)
            rule = registry.get(finding['rule_id'])
            disabled = ((rule_snapshot or {}).get('rules', {}).get(finding['rule_id']) or {}).get('enabled') is False
            if rule and disabled:
                instance = _finding(disabled_rule_result(rule))
                instance['dependency_document_types'] = sorted(types)
            elif rule:
                bundle = build_bundle([docs[i] for i in document_ids])
                multiple_first = any(len(bundle.all(t)) > 1 for t in types.intersection(SUPPORT))
                if ambiguous or multiple_first:
                    result = RuleResult(rule.id, rule.name, rule.dimension, Status.WARN,
                        why='本支付指令有未决关联或多份关联材料；按保留的全部引用交AI逐项继续，不取首份材料作基准。')
                else:
                    try:
                        result = rule.evaluate(bundle)
                    except Exception as exc:
                        result = RuleResult(rule.id, rule.name, rule.dimension, Status.WARN,
                            why='分组计算未完成：' + type(exc).__name__)
                result.rule_no, result.sub_no = rule.rule_no, rule.sub_no
                instance = _finding(result)
                instance['dependency_document_types'] = sorted(types)
            instance.update(finding_id=finding['rule_id'] + '__' + group['scope_id'],
                            document_ids=document_ids, transaction_scope=scope,
                            unscoped_rule_result={k: finding.get(k) for k in ('status', 'raw_status', 'why', 'evidence')})
            scoped.append(instance)
    return scoped
