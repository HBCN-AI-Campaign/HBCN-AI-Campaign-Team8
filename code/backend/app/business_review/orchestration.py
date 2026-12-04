"""Shared review orchestration for HTTP commands and execution workers.

Save inputs in a short transaction, evaluate detached data, then fence writes
against both the material version and the current native execution lease.
"""
from copy import deepcopy
from types import SimpleNamespace

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..rule_engine import run_all
from ..execution.progress import report_progress
from .review_configuration import scoped_task_review
from .service import (
    create_review_run, eager_load_verifications, evaluate_review,
    input_fingerprint, latest_review_run, lock_task_inputs,
)


def prepare_review_snapshot(db, task):
    """Save validated inputs, then release all SQL locks before external calls."""
    db.flush()
    task = lock_task_inputs(db, task)
    if task.status == models.TaskStatus.COMPLETED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="已归档任务不可重新运行审核")
    eager_load_verifications(db, task)

    def snapshot(row):
        return SimpleNamespace(**{c.key: deepcopy(getattr(row, c.key)) for c in row.__table__.columns})

    task.needs_recheck = True
    detached = snapshot(task)
    detached.documents = []
    for doc in task.documents:
        copy = snapshot(doc)
        copy.field_verifications = [snapshot(row) for row in doc.field_verifications]
        detached.documents.append(copy)
    current = latest_review_run(db, task.id)
    previous = snapshot(current) if current else None
    from ..workbench_mail_service import prepare_mail_snapshot
    detached.workbench_mail = prepare_mail_snapshot(db, task)
    digest = input_fingerprint(detached)
    db.commit()
    return detached, digest, previous


@scoped_task_review
def evaluate_snapshot(task, previous, actor_id, *, run_models=True, field_resolution=None, change_scope=None,
                      rule_snapshot=None, review_knowledge=None):
    """No ORM objects enter this phase; AI failures cannot undo saved inputs."""
    try:
        # This identity comes from the authenticated command/queue, never the
        # task's original submitter. Old queue payloads remain shared-only.
        task.review_knowledge = deepcopy(review_knowledge)
        if review_knowledge is not None and review_knowledge.get('actor_id') != actor_id:
            raise ValueError('审核发起人与冻结资料授权身份不一致')
        old_grant = (getattr(previous, 'decision_model', None) or {}).get('review_knowledge')
        if ((change_scope or {}).get('kind') == 'resume_failed' and review_knowledge is not None
                and (old_grant or {}).get('snapshot_hash') != review_knowledge['snapshot_hash']):
            from ..assistant_review_knowledge import knowledge_affected_findings
            change_scope = {'kind': 'rules', 'rule_ids': [], 'parse_document_ids': [],
                'finding_ids': knowledge_affected_findings(previous, review_knowledge),
                'source_run_id': previous.id, 'force_review': True}
        outdated = []
        if run_models and field_resolution is None and change_scope is not None:
            from .parsing_refresh import outdated_definition_document_ids
            outdated = outdated_definition_document_ids(task)
        if outdated and (change_scope or {}).get('kind') == 'resume_failed':
            # An old result's successful items cannot hide revised field inputs.
            change_scope = {'kind': 'rules', 'rule_ids': [], 'parse_document_ids': outdated}
        if run_models and (change_scope or {}).get('kind') == 'resume_failed':
            from .resume_failed import evaluate_failed
            rule_snapshot = _subject_snapshot(task, rule_snapshot, run_models)
            results = run_all(task.documents, rule_snapshot=rule_snapshot)
            evaluation = evaluate_failed(task, previous, change_scope, rule_snapshot)
            evaluation[1]['change_scope'] = deepcopy(change_scope)
            if hasattr(task, 'workbench_mail'):
                from ..workbench_mail_service import plan_mail_update
                report_progress('mail', '正在更新本轮反馈邮件')
                evaluation[1]['workbench_mail_update'] = plan_mail_update(task.workbench_mail, evaluation[0])
            return results, evaluation, None
        # Relationship load order is not a business input. Match the existing
        # input_fingerprint order before refresh, rules, C1 and reuse hashing.
        # This task is detached: do not reorder ORM collections or nested rows.
        task.documents = sorted(task.documents,
                                key=lambda item: (str(item.type_code), item.doc_code))
        parse_ids = None if change_scope is None else sorted(set(
            (change_scope.get('parse_document_ids') or []) + outdated))
        if (run_models and field_resolution is None and
                (change_scope is None or parse_ids) and any((doc.fields or {}).get('_parsing', {}).get('run_id')
                                                          for doc in task.documents)):
            from .parsing_refresh import refresh_task_documents
            from ..parsing.current import current_parsing
            report_progress('fields', '正在刷新受影响字段，复用已有识别材料')
            shared_before = {doc.doc_code: deepcopy(current_parsing(doc.fields or {}).get('facility_context'))
                             for doc in task.documents}
            refreshed = refresh_task_documents(task, actor_id=actor_id, resolve_with_ai=True,
                document_ids=parse_ids)
            field_resolution = refreshed['field_resolution']
            changed_codes = refreshed['changed_documents']
            if previous is not None and change_scope is not None and changed_codes:
                change_scope = deepcopy(change_scope)
                if change_scope.get('kind') not in {'rules', 'full'}:
                    change_scope.update(kind='rules', rule_ids=[])
                change_scope['changed_document_codes'] = sorted(set(
                    (change_scope.get('changed_document_codes') or []) + changed_codes))
                if any(shared_before[doc.doc_code] != current_parsing(doc.fields or {}).get('facility_context')
                       for doc in task.documents):
                    change_scope['shared_facility_context_changed'] = True
        from .service import persist_working_values
        persist_working_values(task, actor_id)
        rule_snapshot = _subject_snapshot(task, rule_snapshot, run_models)
        results = run_all(task.documents, rule_snapshot=rule_snapshot)
        if run_models:
            report_progress('review_preparing', '正在关联材料并准备本轮审核项')
        evaluation = evaluate_review(task, results, run_models=run_models, previous_run=previous,
                                     rule_snapshot=rule_snapshot, change_scope=change_scope)
        evaluation[1]['change_scope'] = deepcopy(change_scope)
        if run_models and hasattr(task, 'workbench_mail'):
            from ..workbench_mail_service import plan_mail_update
            report_progress('mail', '正在更新本轮反馈邮件')
            evaluation[1]['workbench_mail_update'] = plan_mail_update(task.workbench_mail, evaluation[0])
        return results, evaluation, field_resolution
    except Exception as exc:
        raise HTTPException(502, detail={"code": "REVIEW_EXECUTION_FAILED", "inputs_saved": True,
            "task_code": task.task_code,
            "message": "材料已保存，审核执行未完成；请刷新审核状态并从原入口重试。"}) from exc


def _subject_snapshot(task, rule_snapshot, run_models):
    from .review_configuration import is_guarantee
    if not is_guarantee(task):
        return rule_snapshot
    from .subject_groups import resolve_subjects
    report_progress('subjects', '正在组织担保主体与材料关联')
    return {**(rule_snapshot or {}), 'subjects': resolve_subjects(task, run_models=run_models)}


def lock_review_snapshot(db, snapshot, digest, previous):
    """Apply a current snapshot under the shared material/review version lock."""
    task = lock_task_inputs(db, db.get(models.ReviewTask, snapshot.id))
    current = latest_review_run(db, task.id)
    if current:
        db.refresh(current)
    if (task.status == models.TaskStatus.COMPLETED or input_fingerprint(task) != digest
            or (current.id if current else None) != (previous.id if previous else None)):
        db.rollback()
        raise HTTPException(409, detail={"code": "INPUT_VERSION_CHANGED",
            "message": "材料或审核版本已更新，本次旧结果未写回；请刷新审核状态。"})
    by_id = {doc.id: doc for doc in task.documents}
    for doc in snapshot.documents:
        saved = by_id[doc.id]
        fields = deepcopy(doc.fields or {})
        # These append-only audits are deliberately excluded from the business
        # digest. Keep the locked current copy, including notes added during AI.
        for key in ('_field_edits', '_field_verification_bindings'):
            if key in (saved.fields or {}):
                fields[key] = deepcopy(saved.fields[key])
        saved.fields, saved.field_sources = fields, deepcopy(doc.field_sources)
    suggestion = (getattr(snapshot, 'association_data', None) or {}).get('_subject_suggestions')
    if suggestion is not None and not isinstance((task.association_data or {}).get('_subjects'), dict):
        task.association_data = {**(task.association_data or {}), '_subject_suggestions': deepcopy(suggestion)}
    return task, current


def persist_snapshot_review(db, snapshot, digest, previous, results, evaluation, actor_id, *,
                             field_resolution=None, automatic_resolution=True):
    from ..execution.service import assert_current_execution
    assert_current_execution(db)
    task, current = lock_review_snapshot(db, snapshot, digest, previous)
    # A disposition entered while AI was running belongs to the same inputs.
    # Read it under the task lock instead of restoring an older cached copy.
    findings, decision = evaluation
    planned_mail = decision.pop('workbench_mail_update', None)
    if current:
        old = {f['finding_id']: f for f in current.findings or []}
        for finding in findings:
            prior = old.get(finding['finding_id'], {})
            if finding.get('reused_from_run_id') == current.id and not finding.get('pending_review'):
                finding['resolution'] = deepcopy(prior.get('resolution'))
            elif prior.get('resolution'):
                finding.update(previous_resolution=deepcopy(prior['resolution']),
                    previous_resolution_run_id=current.id, resolution_review_required=True,
                    requires_resolution=True)
    db.query(models.CheckResult).filter_by(task_id=task.id).delete()
    persisted = []
    for r in results:
        db.add(models.CheckResult(
            task_id=task.id, rule_id=r.rule_id, rule_name=r.rule_name,
            rule_no=getattr(r, "rule_no", 0) or 0,
            sub_no=getattr(r, "sub_no", 0) or 0,
            dimension=r.dimension, status=r.status.value,
            why=r.why, suggestion=r.suggestion, detail=r.detail,
        ))
        persisted.append(r)
    review = create_review_run(db, task, results=results, actor_id=actor_id, evaluation=evaluation)
    if not any(f.get('pending_review') for f in findings):
        data = deepcopy(task.association_data or {})
        data.pop('pending_review_changes', None)
        task.association_data = data
    if current and decision.get('reused_run_id') == current.id:
        reused = {f['finding_id'] for f in findings if f.get('reused_from_run_id') == current.id}
        review.advisories = {key: deepcopy(value) for key, value in (current.advisories or {}).items()
                            if key in reused}
    if field_resolution is not None:
        review.decision_model = {**(review.decision_model or {}), 'field_resolution': field_resolution}
    if field_resolution is not None and automatic_resolution:
        db.add(models.BusinessReviewEvent(run_id=review.id, task_id=task.id, actor_id=actor_id,
            action='resolve_fields_ai', reason='现有写入主链自动完成未处理字段并继续初审', detail=field_resolution))
    if planned_mail is not None:
        from ..workbench_mail_service import apply_planned_update
        apply_planned_update(db, task, review, planned_mail, actor_id)
    return persisted


def run_and_persist(db: Session, task: "models.ReviewTask", actor_id: int | None = None, *,
                     run_models: bool = True, field_resolution: dict | None = None,
                     advance_stage: bool = False, change_scope: dict | None = None) -> list:
    """Commit inputs, evaluate outside SQL, then persist only a current result.

    The caller commits the short result transaction. Saved inputs survive an
    execution failure; previous results remain visible with their input version.
    """
    if settings.BUSINESS_EXECUTION_MODE == 'postgres':
        from .execution import enqueue_review
        from ..execution.service import assert_current_execution
        assert_current_execution(db)
        enqueue_review(db, task, actor_id, advance_stage=advance_stage, change_scope=change_scope)
        return []  # Queued execution is never presented as already-computed rules.
    snapshot, digest, previous = prepare_review_snapshot(db, task)
    from ..assistant_review_knowledge import freeze_review_knowledge
    review_knowledge = freeze_review_knowledge(db, actor_id)
    from .review_configuration import snapshot_for_task
    rule_snapshot = snapshot_for_task(db, task)
    automatic_resolution = field_resolution is None
    results, evaluation, field_resolution = evaluate_snapshot(snapshot, previous, actor_id,
        review_knowledge=review_knowledge,
        run_models=run_models, field_resolution=field_resolution, change_scope=change_scope,
        rule_snapshot=rule_snapshot)
    return persist_snapshot_review(db, snapshot, digest, previous, results, evaluation, actor_id,
        field_resolution=field_resolution, automatic_resolution=automatic_resolution)
