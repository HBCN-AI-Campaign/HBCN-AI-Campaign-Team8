"""Versioned formal mail shared by maker/checker and the existing review flow."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select, text

from . import models
from .business_review.read_digest import input_digest_for_display
from .business_review.rule_settings import applied_disabled, current_configuration_findings
from .business_review.service import input_fingerprint, is_current, latest_review_run, lock_task_inputs
from .workbench_mail_models import WorkbenchMailState, WorkbenchMailVersion, WorkbenchMailReview, now
from .workbench_mail_patch import update_mail

_MAIL_FACT_KEYS = ('finding_id', 'rule_id', 'rule_name', 'status', 'reason', 'why', 'reminder',
                   'risk_level', 'requires_resolution', 'resolution', 'completion_blocked_reason', 'related_fields')
_VERSION_KEYS = ('id', 'task_id', 'parent_version_id', 'review_run_id', 'input_hash', 'findings_hash',
                 'origin', 'actor_id', 'changes_summary', 'created_at', 'language')
_CONTENT_KEYS = ('recipient', 'subject', 'body')

# Project only mail facts and the saved rule identity; add the current settings
# below. General display status restoration must not alter the mail's facts.
_MAIL_REVIEW_SQL = """
SELECT r.id, r.input_hash,
       (SELECT COALESCE(jsonb_agg(jsonb_build_object(
           %s,
           'rule_revision', f.value -> 'rule_revision',
           'execution_error', f.value -> 'c1_review' -> 'service_error'
       ) ORDER BY f.ordinality), '[]'::jsonb)
        FROM jsonb_array_elements(COALESCE(NULLIF(r.findings::jsonb, 'null'::jsonb), '[]'::jsonb))
             WITH ORDINALITY f) AS facts
FROM business_review_runs r WHERE r.task_id = :task_id ORDER BY r.id DESC LIMIT 1
""" % ',\n           '.join(f"'{key}', f.value -> '{key}'" for key in _MAIL_FACT_KEYS)


def mail_facts(findings):
    """Only recorded conclusions/actions, no internal reasoning or model traces."""
    result = []
    for finding in findings or []:
        if applied_disabled(finding):
            continue
        row = {key: deepcopy(finding.get(key)) for key in _MAIL_FACT_KEYS}
        row['execution_error'] = finding.get('execution_error', (finding.get('c1_review') or {}).get('service_error'))
        config = finding.get('current_rule_configuration') or {}
        if config.get('pending_review'):
            row['rule_configuration'] = {key: config.get(key) for key in
                                         ('version', 'content_hash', 'enabled', 'pending_review')}
        result.append(row)
    return sorted(result, key=lambda row: row.get('finding_id') or '')


def facts_hash(facts):
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def finding_changes(before, after):
    old = {row['finding_id']: row for row in before}
    new = {row['finding_id']: row for row in after}
    return {'added': [row for key, row in new.items() if key not in old],
            'removed': [row for key, row in old.items() if key not in new],
            'changed': [{'before': old[key], 'after': row} for key, row in new.items()
                        if key in old and old[key] != row]}


def state_and_version(db, task_id):
    state = db.get(WorkbenchMailState, task_id)
    version = db.get(WorkbenchMailVersion, state.current_version_id) if state and state.current_version_id else None
    return state, version


def version_content(version):
    return {key: deepcopy(getattr(version, key)) for key in (
        'id', 'recipient', 'subject', 'body', 'language', 'source_findings', 'review_run_id', 'input_hash', 'findings_hash')}


def initial_mail(task):
    # Existing feedback style, no customer/sample facts or claims of approval.
    from .business_review.review_configuration import is_guarantee
    material = '担保材料' if is_guarantee(task) else '提款材料'
    return {'id': None, 'recipient': '', 'subject': f'单据审核反馈｜{task.task_code}',
        'body': f'您好，\n\n关于 {task.borrower} 的{material}（任务 {task.task_code}），以下为本次审核反馈。\n\n审核事项待根据当前结果更新。\n\n谢谢。',
        'language': 'zh', 'source_findings': [], 'review_run_id': None, 'input_hash': None, 'findings_hash': None}


def prepare_mail_snapshot(db, task):
    _, version = state_and_version(db, task.id)
    content = version_content(version) if version else initial_mail(task)
    from .business_review.review_configuration import read_config
    config = read_config(task)
    context = {'task_id': task.id, 'privacy_enabled': config['privacy_enabled']}
    if config['privacy_enabled']:
        from .privacy.projection import task_projection
        context['identity_fields'] = {'names': list(task_projection(task).values)}
    # Runtime-only context: _append persists explicit content keys, never this metadata.
    return {**content, '_review_context': context}


def plan_mail_update(base, findings):
    facts = mail_facts(findings)
    changes = finding_changes(base.get('source_findings') or [], facts)
    if any((row.get('current_rule_configuration') or {}).get('pending_review') for row in findings or []):
        result = {'status': 'failed', 'error': '规则配置已变更，请先在审核页重审受影响项，再同步邮件。', 'receipt': {}}
    elif base.get('id') is not None and not any(changes.values()):
        result = {'status': 'ready', 'content': deepcopy(base), 'patch': [],
                  'changes_summary': '审核版本已更新，邮件相关结论未变化；保留原稿。', 'receipt': {'model_trace': []}}
    else:
        try:
            result = update_mail(base, facts, changes)
        except Exception:
            result = {'status': 'failed', 'error': '邮件AI更新未完成，原稿已保留；可重试。', 'receipt': {}}
    return {**result, 'expected_version_id': base.get('id'), 'source_findings': facts,
            'findings_hash': facts_hash(facts)}


def _state(db, task_id):
    state = db.get(WorkbenchMailState, task_id)
    if state is None:
        state = WorkbenchMailState(task_id=task_id)
        db.add(state)
        db.flush()
    return state


def _append(db, task, state, content, *, run_id, input_hash, facts, origin, actor_id,
            changes_summary, patch=None, receipt=None):
    version = WorkbenchMailVersion(task_id=task.id, parent_version_id=state.current_version_id,
        recipient=content['recipient'], subject=content['subject'], body=content['body'], language=content['language'],
        review_run_id=run_id, input_hash=input_hash, findings_hash=facts_hash(facts), source_findings=deepcopy(facts),
        origin=origin, actor_id=actor_id, changes_summary=changes_summary, patch=deepcopy(patch or []),
        ai_receipt=deepcopy(receipt or {}))
    db.add(version)
    db.flush()
    state.current_version_id = version.id
    state.updated_at = now()
    return version


def apply_planned_update(db, task, run, planned, actor_id=None):
    """Caller holds the task/version lock; never call a model inside this write."""
    state = _state(db, task.id)
    state.target_run_id, state.updated_at = run.id, now()
    if state.current_version_id != planned['expected_version_id']:
        state.sync_status, state.sync_error = 'failed', 'AI更新期间经办人已保存新稿，旧补丁未覆盖；请重试同步。'
        return None
    if planned.get('status') != 'ready':
        state.sync_status, state.sync_error = 'failed', planned.get('error') or '邮件尚未同步本轮结果。'
        return None
    findings = current_configuration_findings(db, run.findings)
    if planned.get('findings_hash') != facts_hash(mail_facts(findings)):
        state.sync_status, state.sync_error = 'failed', '审核结果已变化，旧邮件补丁未应用；请重试同步。'
        return None
    version = _append(db, task, state, planned['content'], run_id=run.id, input_hash=run.input_hash,
        facts=planned['source_findings'], origin='ai_sync', actor_id=actor_id,
        changes_summary=planned.get('changes_summary') or '已局部更新', patch=planned.get('patch'), receipt=planned.get('receipt'))
    state.sync_status, state.sync_error = 'synced', None
    return version


def current_binding(db, task):
    run = latest_review_run(db, task.id)
    findings = (deepcopy(run.findings) if task.status == models.TaskStatus.COMPLETED else
                current_configuration_findings(db, run.findings)) if run else []
    pending = any((row.get('current_rule_configuration') or {}).get('pending_review') for row in findings)
    return run, {'run_id': run.id if run else None, 'input_hash': run.input_hash if run else None,
        'findings_hash': facts_hash(mail_facts(findings)) if run else None,
        'rules_pending': pending, 'is_current': bool(run and not pending and is_current(run, task))}


def version_matches(version, binding):
    return bool(version and binding['is_current'] and version.review_run_id == binding['run_id']
        and version.input_hash == binding['input_hash'] and version.findings_hash == binding['findings_hash'])


def _assert_expected(db, task, expected_version_id, expected_run_id):
    state, version = state_and_version(db, task.id)
    run = latest_review_run(db, task.id)
    if (version.id if version else None) != expected_version_id or (run.id if run else None) != expected_run_id:
        raise HTTPException(409, '邮件或审核版本已变化，请刷新后重试；未覆盖新稿。')
    return state, version, run


def mutable_task(db, task):
    task = lock_task_inputs(db, task)
    if task.status == models.TaskStatus.COMPLETED:
        raise HTTPException(409, '已归档case邮件只读。')
    return task


def save_mail(db, task, user, payload):
    if user.role != models.Role.OPERATOR:
        raise HTTPException(403, '仅maker可编辑正式邮件，checker正文只读。')
    task = mutable_task(db, task)
    _, prior, run = _assert_expected(db, task, payload.expected_version_id, payload.expected_review_run_id)
    if payload.expected_task_input_hash != input_fingerprint(task):
        raise HTTPException(409, '材料已变化，请刷新后保存邮件。')
    state = _state(db, task.id)
    content = {key: getattr(payload, key) for key in ('recipient', 'subject', 'body', 'language')}
    if prior and all(content[key] == getattr(prior, key) for key in content):
        return prior
    # Editing a stale draft never claims its findings were synchronized.
    basis = version_content(prior) if prior else {
        'review_run_id': run.id if run else None, 'input_hash': run.input_hash if run else None,
        'source_findings': mail_facts(current_configuration_findings(db, run.findings)) if run else []}
    version = _append(db, task, state, content, run_id=basis['review_run_id'], input_hash=basis['input_hash'],
        facts=basis['source_findings'], origin='maker', actor_id=user.id, changes_summary='经办人编辑保存')
    binding = current_binding(db, task)[1]
    if version_matches(version, binding):
        state.sync_status, state.sync_error = 'synced', None
    return version


def _review_record(db, version, binding):
    if not version_matches(version, binding):
        return None
    return db.query(WorkbenchMailReview).filter_by(version_id=version.id,
        review_run_id=binding['run_id'], input_hash=binding['input_hash'],
        findings_hash=binding['findings_hash']).order_by(WorkbenchMailReview.id.desc()).first()


def guarantee_checker_allowed(task, user):
    """Keep guarantee final decisions within the explicitly assigned reviewer."""
    from .business_review.review_configuration import is_guarantee
    return (not is_guarantee(task) or
            (user.role == models.Role.REVIEWER and task.assigned_reviewer_id == user.id
             and task.status == models.TaskStatus.TO_RECHECK))


def review_mail(db, task, user, payload):
    if user.role != models.Role.REVIEWER:
        raise HTTPException(403, '仅checker可明确复核邮件。')
    task = mutable_task(db, task)
    if not guarantee_checker_allowed(task, user):
        raise HTTPException(403, '仅指定复核人可在待复核时复核担保邮件。')
    _, version, _ = _assert_expected(db, task, payload.expected_version_id, payload.expected_review_run_id)
    _, binding = current_binding(db, task)
    if not version_matches(version, binding) or payload.findings_hash != binding['findings_hash']:
        raise HTTPException(409, '邮件尚未同步当前有效审核结果，不能登记复核。')
    row = _review_record(db, version, binding)
    if row:
        return row
    row = WorkbenchMailReview(task_id=task.id, version_id=version.id, review_run_id=binding['run_id'],
        input_hash=binding['input_hash'], findings_hash=binding['findings_hash'], actor_id=user.id)
    db.add(row)
    db.flush()
    return row


def assert_mail_reviewed(db, task, run=None):
    """Archive contract: caller retains its existing permissions/hard boundaries and task lock."""
    _, version = state_and_version(db, task.id)
    latest, binding = current_binding(db, task)
    if run is not None and (latest is None or latest.id != run.id):
        raise ValueError('审核版本已更新，请刷新后归档。')
    record = _review_record(db, version, binding)
    if record is None:
        raise ValueError('当前邮件尚未同步并经checker明确复核，不能关闭归档。')
    return record


def _version_out(version, include_body=True):
    result = {key: getattr(version, key) for key in _VERSION_KEYS}
    if include_body:
        result.update(recipient=version.recipient, subject=version.subject, body=version.body)
    return result


def _binding_for_display(db, task_id, digest, *, frozen=False):
    if db.get_bind().dialect.name == 'postgresql':
        row = db.execute(text(_MAIL_REVIEW_SQL), {'task_id': task_id}).mappings().first()
        findings = (row['facts'] or []) if row else []
    else:
        # Isolated SQLite checks use the same original hash algorithm without
        # loading decision_model, advisories or any other run audit columns.
        row = db.execute(select(models.BusinessReviewRun.id, models.BusinessReviewRun.input_hash,
            models.BusinessReviewRun.findings).where(models.BusinessReviewRun.task_id == task_id)
            .order_by(models.BusinessReviewRun.id.desc()).limit(1)).mappings().first()
        findings = (row['findings'] or []) if row else []
    if row and not frozen:
        findings = current_configuration_findings(db, findings)
    facts = mail_facts(findings)
    pending = any((item.get('current_rule_configuration') or {}).get('pending_review') for item in findings)
    return {'run_id': row['id'] if row else None, 'input_hash': row['input_hash'] if row else None,
            'findings_hash': facts_hash(facts) if row else None,
            'rules_pending': pending, 'is_current': bool(row and not pending and row['input_hash'] == digest)}


def mail_response(db, task, user):
    digest = input_digest_for_display(db, task)
    binding = _binding_for_display(db, task.id, digest, frozen=task.status == models.TaskStatus.COMPLETED)
    state = db.get(WorkbenchMailState, task.id)
    version = None
    if state and state.current_version_id:
        row = db.execute(select(*(getattr(WorkbenchMailVersion, key) for key in (*_VERSION_KEYS, *_CONTENT_KEYS)))
            .where(WorkbenchMailVersion.id == state.current_version_id)).mappings().first()
        version = SimpleNamespace(**row) if row else None
    reviewed = _review_record(db, version, binding)
    versions = db.execute(select(*(getattr(WorkbenchMailVersion, key) for key in _VERSION_KEYS))
        .where(WorkbenchMailVersion.task_id == task.id).order_by(WorkbenchMailVersion.id.desc())).mappings().all()
    current = version_matches(version, binding)
    sync_status = 'synced' if current else 'failed' if state and state.sync_status == 'failed' else 'not_synced'
    record = None if reviewed is None else {key: getattr(reviewed, key) for key in (
        'id', 'version_id', 'review_run_id', 'actor_id', 'created_at', 'input_hash', 'findings_hash')}
    return {'current': _version_out(version) if version else None,
        'versions': [dict(v) for v in versions], 'current_review': binding,
        'task_input_hash': digest, 'sync_status': sync_status,
        'sync_error': ('规则配置已变更，请先在审核页重审受影响项，再同步邮件。' if binding['rules_pending'] else
                       state.sync_error if state and not current else None),
        'reviewed': bool(reviewed), 'review_record': record,
        'can_edit': user.role == models.Role.OPERATOR and task.status != models.TaskStatus.COMPLETED,
        'can_review': (user.role == models.Role.REVIEWER and task.status != models.TaskStatus.COMPLETED
                       and guarantee_checker_allowed(task, user))}
