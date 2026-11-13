"""Bind the submitted rule revisions to existing finding instances, without SQL."""
from copy import deepcopy
import hashlib
import json
import re

from ..rule_management.sdk_adapter import finding_metadata, sdk_binding


def bind_rule_settings(task, findings, snapshot):
    if snapshot is None:
        return {}  # Historical executions did not record a settings version.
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
                reason='本版本规则已停用AI初审，本项未执行，不代表通过。', reminder=[])
            finding.update(status='needs_review', why=row['reason'], reason=row['reason'],
                requires_resolution=True, c1_review={**row, 'final_approval': False},
                risk_level=None, risk_reason=None, route=row['route'])
    return bindings


def snapshot_receipt(snapshot):
    if snapshot is None:
        return {'status': 'not_recorded', 'snapshot_hash': None}
    return dict(status='recorded', format=snapshot['format'], snapshot_hash=snapshot['snapshot_hash'],
                review_model=snapshot.get('review_model', 'deepseek-v4.1-flash'),
                versions={key: dict(version=row['version'], content_hash=row['content_hash'])
                          for key, row in snapshot['rules'].items()})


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
