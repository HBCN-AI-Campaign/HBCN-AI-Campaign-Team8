"""Bind the submitted rule revisions to existing finding instances, without SQL."""
from copy import deepcopy
import hashlib
import json
import re

from ..rule_management.sdk_adapter import finding_metadata, sdk_binding


def bind_rule_settings(task, findings, snapshot):
    if snapshot is None:
        return {}  # Historical executions did not record a settings version.
    findings[:] = [item for item in findings
                   if item.get('rule_id') not in snapshot.get('deleted_rules', {})]
    bindings = {}
    for finding in findings:
        if finding.get('tier') == 'parse_quality':
            continue
        rule_id = finding['rule_id']
        if rule_id not in snapshot['rules']:
            if re.fullmatch(r'R\d+S\d+', rule_id):
                raise ValueError('RULE_SETTINGS_RULE_MISSING')
            continue  # Unnumbered specialist/aggregate findings keep their path.
        binding = sdk_binding(snapshot, rule_id, finding['finding_id'], task.documents,
                              document_ids=finding.get('document_ids'))
        bindings[finding['finding_id']] = binding
        finding.update(finding_metadata(binding))
        if binding['skip_ai']:
            finding.setdefault('rule_result_before_c1', {key: deepcopy(finding.get(key)) for key in
                ('raw_status', 'status', 'why', 'automation_blocked', 'completion_cause')})
            row = dict(status='needs_review', value=None, stage='skipped', route='rule_settings_disabled',
                execution_status='not_run', model=None, confidence=None, evidence_refs=[], trace=[],
                reason='本版本已停用这项检查，规则计算及AI均未执行，不代表通过。', reminder=[])
            finding.update(status='needs_review', raw_status='skip', why=row['reason'], reason=row['reason'],
                requires_resolution=False, c1_review={**row, 'final_approval': False},
                automation_blocked=False, completion_cause=None, hard_rule_difference=False,
                risk_level=None, risk_reason=None, route=row['route'])
    return bindings


def annotate_current_rule_configuration(findings, snapshot):
    """Current-case read overlay only; never replace the saved execution revision.

    History readers deliberately do not call this helper. Consumers exclude a
    currently disabled check from effective risk while keeping its saved verdict
    available as history, and show pending_review until an explicit application.
    """
    rows = deepcopy(findings)
    for item in rows:
        current = (snapshot or {}).get('rules', {}).get(item.get('rule_id'))
        deleted = (snapshot or {}).get('deleted_rules', {}).get(item.get('rule_id'))
        if deleted:
            item['current_rule_configuration'] = dict(enabled=False, deleted=True,
                version=deleted['version'], content_hash=deleted['content_hash'],
                applied=False, pending_review=True,
                notice='当前配置已删除本项；历史结果保留，显式重审后移出当前审核。')
            continue
        if not current:
            continue
        revision = item.get('rule_revision') or {}
        applied = all(revision.get(key) == current.get(key) for key in ('version', 'content_hash'))
        enabled = current.get('enabled', True)
        notice = ('当前配置已停用这项检查；旧版本结果待应用，历史结论保留。' if not enabled else
                  '规则配置已变更；旧版本结果待应用。') if not applied else (
                  '已停用这项检查；本版本未执行，不代表通过。' if not enabled else '')
        item['current_rule_configuration'] = dict(enabled=enabled,
            version=current['version'], content_hash=current['content_hash'],
            applied=applied, pending_review=not applied, notice=notice)
    return rows


def snapshot_receipt(snapshot):
    if snapshot is None:
        return {'status': 'not_recorded', 'snapshot_hash': None}
    return dict(status='recorded', format=snapshot['format'], snapshot_hash=snapshot['snapshot_hash'],
                deleted_versions={key: dict(version=row['version'], content_hash=row['content_hash'])
                                  for key, row in snapshot.get('deleted_rules', {}).items()},
                review_model=snapshot.get('review_model', 'deepseek-v4.1-flash'),
                rule_set_id=snapshot.get('rule_set_id','disbursement'),
                definition_hash=snapshot.get('definition_hash'),
                **({'system_context': deepcopy(snapshot['system_context'])} if 'system_context' in snapshot else {}),
                versions={key: dict(version=row['version'], content_hash=row['content_hash'])
                          for key, row in snapshot['rules'].items()})


def current_configuration_findings(db, findings):
    """Read-only current settings for mail/closure, retaining execution history."""
    from ..rule_management.service import CatalogUnavailable, capture_snapshot
    try:
        sets = {(item.get('rule_revision') or {}).get('rule_set_id', 'disbursement') for item in (findings or [])
                if item.get('tier') != 'parse_quality'} or {'disbursement'}
        snapshots = [capture_snapshot(db) if identity == 'disbursement' else capture_snapshot(db, identity)
                     for identity in sorted(sets)]
        snapshot = {'rules': {}, 'deleted_rules': {}}
        for part in snapshots:
            snapshot['rules'].update(part.get('rules', {}))
            snapshot['deleted_rules'].update(part.get('deleted_rules', {}))
    except CatalogUnavailable:
        return deepcopy(findings or [])  # Historical installations without a catalog.
    return annotate_current_rule_configuration(findings or [], snapshot)


def applied_disabled(finding):
    current = finding.get('current_rule_configuration')
    if current:
        return current.get('enabled') is False and current.get('applied') is True
    return (finding.get('rule_revision') or {}).get('enabled') is False


def review_version_binding(run, task_code: str) -> dict:
    """Return the stable version identity shared by API, report, and mail clients."""
    if run is None:
        return {'schema': 'business-review-version/1', 'status': 'not_run',
                'task_code': task_code, 'run_id': None, 'input_hash': None,
                'rule_snapshot_status': 'not_recorded', 'rule_snapshot_hash': None,
                'binding_hash': None}

    receipt = (run.decision_model or {}).get('rule_settings_snapshot')
    status = receipt.get('status') if isinstance(receipt, dict) else 'not_recorded'
    digest = receipt.get('snapshot_hash') if isinstance(receipt, dict) else None
    if status == 'recorded' and not (isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest)):
        status, digest = 'invalid', None
    elif status != 'recorded':
        status, digest = 'not_recorded', None
    identity = {
        'schema': 'business-review-version/1',
        'status': 'recorded',
        'task_code': task_code,
        'run_id': run.id,
        'input_hash': run.input_hash,
        'rule_snapshot_status': status,
        'rule_snapshot_hash': digest,
    }
    identity['binding_hash'] = hashlib.sha256(json.dumps(
        identity, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()
    return identity
