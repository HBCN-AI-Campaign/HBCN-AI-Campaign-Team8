"""Bind C1 reuse to the actual batch input and recorded evidence reads."""
import hashlib
import json
from pathlib import Path

from .verifications import effective_statuses


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     default=str, separators=(',', ':')).encode()).hexdigest()


def code_version():
    root = Path(__file__).resolve().parent
    files = list((root.parent / 'rule_engine').glob('*.py'))
    files += [root / name for name in ('c1.py', 'c1_workflow.py', 'c1_rule_review.py',
                                      'risk_baseline.py', 'incremental.py', 'verifications.py', 'service.py',
                                      'rule_settings.py', 'transaction_groups.py', 'subject_groups.py',
                                      'review_configuration.py')]
    files += [root.parent / 'rule_management/sdk_adapter.py', root.parent / 'rule_management/system_fields.py']
    files += list((root.parent / 'parsing').glob('*.py'))
    files += [root.parent / 'assistant_business.py', root.parent / 'assistant_readiness.py']
    files += [root.parent / 'assistant_review_knowledge.py']
    project = root.parents[3]
    runtime = project / 'code/assistant-runtime'
    files += [path for path in (runtime / 'src').glob('*.ts')
              if not path.name.endswith('.test.ts')]
    files += list((runtime / '.opencode/skills').glob('*/SKILL.md'))
    files += [project / 'database/material/checklist_rules.json',
              project / 'database/material/field_source_context.json',
              project / 'database/material/rule_risk_baseline.json',
              project / 'docs/integration/第八套规则到网站finding映射-20261026.json']
    return _digest([(str(path.name), hashlib.sha256(path.read_bytes()).hexdigest())
                    for path in sorted(files)])


def _rule_revisions(finding, snapshot, source_mapping):
    """Only revisions that can change this finding's current C1 question."""
    if finding.get('tier') == 'parse_quality' or finding.get('node_type') == 'parse_quality':
        return None
    rule_id = finding['rule_id']
    if rule_id == 'FACILITY_APPLICABILITY':
        return None  # System facility gate has no editable rule definition.
    rules = snapshot['rules']
    if rule_id in rules:
        row = rules[rule_id]
        return {'revisions': [[rule_id, row['version'], row['content_hash']]]}

    # An aggregate may name several numbered source subrules. Resolve only
    # their explicit source IDs/sequence numbers; never infer from prose.
    source = source_mapping.get('source_definition') or {}
    group_id = source.get('source_business_group_id') or source.get('id')
    keys = {(group_id, sub['seq']) for sub in source.get('sub_rules') or []
            if isinstance(sub, dict) and type(sub.get('seq')) is int}
    if source_mapping.get('status') == 'mapped' and keys and len(keys) == len(source.get('sub_rules') or []):
        covered, revisions = set(), []
        for numbered_id, row in rules.items():
            mapping = row.get('source_mapping') or {}
            definition = mapping.get('source_definition') or {}
            numbered_group = definition.get('source_business_group_id') or definition.get('id')
            matched = keys & {(numbered_group, sub['seq'])
                              for sub in definition.get('sub_rules') or []
                              if isinstance(sub, dict) and type(sub.get('seq')) is int}
            if matched:
                covered.update(matched)
                revisions.append([numbered_id, row['version'], row['content_hash']])
        if covered == keys:
            return {'revisions': sorted(revisions)}
    # Unknown dependency: preserve safety rather than reusing a possibly stale result.
    return {'snapshot_hash': snapshot['snapshot_hash']}


def _source_mapping(finding, snapshot):
    from .c1_rule_review import _source_rule
    revision=((snapshot or {}).get('rules') or {}).get(finding['rule_id']) or {}
    return revision.get('source_mapping') or _source_rule(finding['rule_id'])


def _scope(finding):
    subject=finding.get('subject_scope')
    if subject:
        return {'scope_id':subject.get('id'),'document_ids':finding.get('document_ids',[]),
                'subject':subject,'kind':'guarantee_subject'}
    return finding.get('transaction_scope')


def batch_rule_dependencies(findings, snapshot):
    """Match C1 material batches and bind every prompt actually shared with a finding."""
    from .c1 import Question, review_batch_key, review_batches
    from .c1_rule_review import _source_rule
    from .c1_workflow import node_type

    pending, sources = [], {}
    for finding in findings:
        if (finding.get('tier') == 'parse_quality'
                or node_type(finding['rule_id']) != 'business_c1'
                or finding.get('rule_settings_enabled') is False):
            continue
        rule_id = finding['rule_id']
        mapping = _source_mapping(finding,snapshot)
        definition = mapping.get('source_definition') or {}
        if snapshot is not None and rule_id in snapshot['rules']:
            # Numbered C1 questions replace source subrules with this rule's
            # editable prompt and inherit only the source group's docs.
            docs = definition.get('docs') or []
            definition = {'docs': docs, 'sub_rules': [{'docs': docs}]}
        sources[finding['finding_id']] = (finding, mapping)
        revision = (snapshot or {}).get('rules', {}).get(rule_id) or {}
        pending.append((Question(finding['finding_id'], ''), {
            'source_definition': definition, 'transaction_scope': _scope(finding),
            'rule_settings': {'dependencies': revision.get('dependencies') or []}}))
    dependencies = {}
    for batch, _ in review_batches({}, pending):
        members = [sources[q.id] for q, _ in batch]
        types = sorted(set().union(*(set(review_batch_key(rule)) for _, rule in batch)))
        group_id = _digest([q.id for q, _ in batch])
        peers = [[finding['finding_id'], {
            'revision': _rule_revisions(finding, snapshot, mapping) if snapshot is not None else None,
            'definition_hash': _digest(mapping.get('source_definition')),
            'deterministic': {name: finding.get(name) for name in
                ('rule_name', 'rule_no', 'sub_no', 'status', 'raw_status', 'why', 'suggestion',
                 'evidence', 'automation_blocked', 'completion_cause')},
        }]
                 for finding, mapping in members]
        for finding, _ in members:
            dependencies[finding['finding_id']] = {'group_id': group_id,
                'document_types': types, 'peers': peers,
                'transaction_scope': _scope(finding)}
    return dependencies


def basis(task, finding, version, document_cache, *, rule_snapshot=None, batch_dependencies=None):
    from .c1_rule_review import _source_rule
    from .service import _pdf_content_fingerprint, case_customer_identity
    from ..parsing.current import current_parsing

    definition = _source_mapping(finding,rule_snapshot)
    source = definition.get('source_definition') or {}
    types = set(batch_dependencies['document_types']) if isinstance(batch_dependencies, dict) else set(source.get('docs') or [])
    if not isinstance(batch_dependencies, dict):
        for sub in source.get('sub_rules') or []:
            types.update(sub.get('docs') or [])
        revision=((rule_snapshot or {}).get('rules') or {}).get(finding['rule_id']) or {}
        types.update(d['document_type'] for d in revision.get('dependencies') or [])
    scope=_scope(finding)
    scope_ids=set(scope.get('document_ids',[])) if scope else None
    diagnostic = finding.get('tier') == 'parse_quality'
    diagnostic_code = (finding.get('evidence') or [[None, None]])[0][1] if diagnostic else None
    documents = []
    for doc in task.documents:
        if scope_ids is not None and getattr(doc,'id',None) not in scope_ids:
            continue
        type_code = getattr(doc.type_code, 'value', doc.type_code)
        if diagnostic and doc.doc_code != diagnostic_code:
            continue
        if not diagnostic and types and type_code not in types:
            continue
        if doc.doc_code in document_cache:
            documents.append(document_cache[doc.doc_code])
            continue
        fields = doc.fields or {}
        payload = dict(doc_code=doc.doc_code, doc_id=getattr(doc, 'id', None), type_code=type_code,
            fields={k: v for k, v in fields.items() if not k.startswith('_')},
            projection=fields.get('_rule_fields'), parsing=current_parsing(fields),
            adoptions=fields.get('_auto_adoptions'),
            # Edit timestamps/verification notes are audit, not business inputs.
            edited_keys=sorted({e['field_key'] for e in fields.get('_field_edits') or []
                                if e.get('field_key')}),
            verified=effective_statuses(doc), sources=doc.field_sources,
            pdf_file=doc.pdf_file, pdf_sha256=_pdf_content_fingerprint(doc.pdf_file))
        document_cache[doc.doc_code] = dict(doc_code=doc.doc_code, doc_id=getattr(doc, 'id', None), type_code=type_code,
                                           input_hash=_digest(payload))
        documents.append(document_cache[doc.doc_code])
    payload = dict(policy=3, code_version=version, definition=definition,
        transaction_scope=scope,
        identity=finding['finding_id'], task_facts=[task.borrower, task.drawdown_currency,
                                                   str(task.drawdown_amount)],
        document_index=sorted([dict(doc_code=d.doc_code, doc_id=getattr(d, 'id', None),
                                    type_code=getattr(d.type_code, 'value', d.type_code))
                               for d in task.documents if scope_ids is None or getattr(d,'id',None) in scope_ids], key=lambda row: row['doc_code']),
        # FOL allocation/product selection can affect rules beyond scalar fields.
        shared_facility_context=[dict(doc_code=d.doc_code,
            context=current_parsing(d.fields or {}).get('facility_context'))
            for d in task.documents if (scope_ids is None or getattr(d,'id',None) in scope_ids) and current_parsing(d.fields or {}).get('facility_context')],
        documents=sorted(documents, key=lambda d: d['doc_code']),
        deterministic={k: finding.get(k) for k in ('rule_name', 'rule_no', 'sub_no', 'status',
                        'raw_status', 'why', 'suggestion', 'evidence', 'automation_blocked', 'completion_cause')})
    if rule_snapshot is not None:
        payload['rule_settings'] = _rule_revisions(finding, rule_snapshot, definition)
        if 'system_context' in rule_snapshot:
            payload['system_context'] = rule_snapshot['system_context']
    from .review_configuration import read_config
    config=read_config(task)
    if config['rule_set_id']!='disbursement' or config['privacy_enabled']:
        payload['review_configuration']={
            'rule_set_id':config['rule_set_id'],'privacy_enabled':config['privacy_enabled'],
            'definition_hash':(rule_snapshot or {}).get('definition_hash') or _digest(config.get('definition',{}))}
    if getattr(task, 'review_knowledge', None) is not None:
        payload['review_knowledge'] = task.review_knowledge['snapshot_hash']
    if identity := case_customer_identity(task):
        payload['case_customer_identity'] = identity
    if batch_dependencies is not None:
        payload['batch_dependencies'] = batch_dependencies
    return dict(hash=_digest(payload), policy=3, code_version=version,
                rule_settings=payload.get('rule_settings'),
                batch_dependencies=payload.get('batch_dependencies'),
                scope='diagnostic_document' if diagnostic else ('associated_batch' if types else 'whole_authorized_task'),
                document_types=sorted(types),
                document_codes=[d['doc_code'] for d in documents])
