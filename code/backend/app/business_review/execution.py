"""Durable adapters around the existing rule/C1/SDK chain."""
import hashlib
import logging
import time
from copy import deepcopy

from sqlalchemy import select, literal
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from .. import models
from ..database import SessionLocal
from ..execution.registry import register_handler
from ..execution.service import (_SUMMARY_COLUMNS, _job, _project_facts, accept_execution,
                                 get_execution, retry_execution, store_result)
from .service import eager_load_verifications, input_fingerprint, lock_task_inputs, persist_working_values


def _checker_recheck_requested(db, task, actor_id, fields_only):
    from .review_configuration import is_guarantee
    if (fields_only or task.status != models.TaskStatus.TO_RECHECK
            or task.assigned_reviewer_id != actor_id or not is_guarantee(task)):
        return False
    actor = db.get(models.User, actor_id)
    return bool(actor and actor.is_active and actor.role == models.Role.REVIEWER)


def _restore_checker_recheck(task, payload):
    from .review_configuration import is_guarantee
    if (payload.get('checker_recheck') is True
            and task.status == models.TaskStatus.AI_REVIEWING
            and task.assigned_reviewer_id == payload.get('actor_id')
            and is_guarantee(task)):
        task.status = models.TaskStatus.TO_RECHECK


def enqueue_review(db, task, actor_id, *, advance_stage=False, stage='review', document_id=None,
                   change_scope=None, fields_only=False, field_keys=None, cached_only=False):
    association = task.association_data or {}
    from .review_configuration import is_guarantee
    checker_recheck = _checker_recheck_requested(db, task, actor_id, fields_only)
    if not fields_only and not is_guarantee(task) and task.association_confirmation_required and not association.get('confirmed'):
        from fastapi import HTTPException
        raise HTTPException(409, detail='请先确认支付指令与支持材料的关联')
    db.flush()
    if fields_only:
        if stage != 'refresh' or not document_id or not field_keys:
            raise ValueError('Field-only refresh requires one document and selected fields')
        field_keys = sorted(set(field_keys))
        rule_snapshot = review_knowledge = None
    else:
        eager_load_verifications(db, task)
        persist_working_values(task, actor_id)
        from ..rule_management.service import CatalogUnavailable
        try:
            from .review_configuration import snapshot_for_task
            context = None
            if (change_scope or {}).get('kind') == 'resume_failed':
                from .service import latest_review_run
                previous = latest_review_run(db, task.id)
                receipt = ((previous.decision_model or {}).get('rule_settings_snapshot') or {}) if previous else {}
                # An old receipt without context stays unknown, never invent a new
                # date for a continuation of that historical review.
                context = receipt.get('system_context', {})
            rule_snapshot = snapshot_for_task(db, task, system_context=context)
        except CatalogUnavailable as exc:
            from fastapi import HTTPException
            raise HTTPException(503, detail={'code': 'RULE_SETTINGS_UNAVAILABLE',
                'message': str(exc)}) from exc
        from ..assistant_review_knowledge import freeze_review_knowledge
        review_knowledge = freeze_review_knowledge(db, actor_id)
    version = input_fingerprint(task)
    batch = f'task:{task.id}' + (f':doc:{document_id or "all"}' if stage == 'refresh' else '')
    if fields_only:
        batch += ':fields:' + ','.join(field_keys) + (':cached' if cached_only else ':resolve')
    elif (change_scope or {}).get('kind') == 'resume_failed':
        if (rule_snapshot['snapshot_hash'] != change_scope.get('rule_snapshot_hash')
                or any(key in change_scope and change_scope[key]!=rule_snapshot.get(key)
                       for key in ('rule_set_id','definition_hash'))):
            from .service import latest_review_run
            from .scoped_review import review_scope
            change_scope = review_scope(latest_review_run(db, task.id), task, rule_snapshot)
        else:
            batch += f':resume:{change_scope["source_run_id"]}'
    if not fields_only and rule_snapshot.get('system_context'):
        import json
        batch += ':system:' + json.dumps(rule_snapshot['system_context'], sort_keys=True)
    if not fields_only and (change_scope or {}).get('kind') in {'rules', 'full'}:
        import json
        batch += ':partial:' + json.dumps(change_scope, sort_keys=True)
    from .incremental import code_version
    if fields_only:
        batch = hashlib.sha256(f'{batch}:version:{version}:code:{code_version()}'.encode()).hexdigest()
    else:
        # execution_requests.batch_id is VARCHAR(64); hash the full identity rather
        # than appending a 64-character version to an already nonempty task key.
        batch = hashlib.sha256(f'{batch}:rules:{code_version()}:settings:{rule_snapshot["snapshot_hash"]}:definition:{rule_snapshot.get("definition_hash", "")}:model:{rule_snapshot.get("review_model", "deepseek-v4.1-flash")}:knowledge:{review_knowledge["snapshot_hash"]}'.encode()).hexdigest()
    payload = {'actor_id': actor_id, 'advance_stage': advance_stage, 'document_id': document_id,
        'checker_recheck': checker_recheck,
        'change_scope': change_scope}
    if fields_only:
        payload.update(fields_only=True, field_keys=field_keys, cached_only=bool(cached_only))
    else:
        payload.update(review_knowledge=review_knowledge, rule_settings_snapshot=deepcopy(rule_snapshot))
    row = accept_execution(db, owner_id=task.submitted_by or actor_id, stage=stage,
        task_id=task.id, batch_id=batch, input_version=version, payload=payload)
    current = get_execution(db, row.id, row.owner_id)
    if current['state'] == 'failed':
        retry_execution(db, row.id, row.owner_id)
    if not fields_only:
        task.needs_recheck = current['state'] != 'completed'
    # 审核与经办人提交终审分开；读取已完成的幂等请求不改变已提交状态。
    if not fields_only and task.status not in (models.TaskStatus.COMPLETED, models.TaskStatus.NEED_SUPPLEMENT):
        if current['state'] != 'completed' or task.status != models.TaskStatus.TO_RECHECK:
            task.status = models.TaskStatus.AI_REVIEWING
    return row


def enqueue_association(db, task, actor_id):
    """Run only the existing payment-material inference, then wait for its maker."""
    db.flush()
    version = input_fingerprint(task)
    from .incremental import code_version
    batch = hashlib.sha256(f'task:{task.id}:association:{version}:{code_version()}'.encode()).hexdigest()
    row = accept_execution(db, owner_id=task.submitted_by or actor_id, stage='review',
        task_id=task.id, batch_id=batch, input_version=version,
        payload={'actor_id': actor_id, 'association_only': True})
    task.association_data = {**(task.association_data or {}), 'status': 'queued', 'required': True, 'confirmed': False}
    task.needs_recheck = False
    return row


def latest_execution(db, task_id):
    row = db.execute(select(*[column for column in _SUMMARY_COLUMNS if column.key != 'payload'],
        literal({}, type_=models.ExecutionRequest.payload.type).label('payload'),
        models.ExecutionRequest.result['progress'].label('progress')).where(models.ExecutionRequest.task_id == task_id,
        models.ExecutionRequest.stage.in_(['parse', 'submit', 'review', 'refresh']))
        .order_by(models.ExecutionRequest.created_at.desc(), models.ExecutionRequest.id.desc()).limit(1)).first()
    return _project_facts(row, _job(db, row.job_id), None)['execution'] if row else None


def latest_executions(db, task_ids):
    """批量版 latest_execution：一次查出每个任务最新一条执行记录 + 一次批量取 job，
    避免在任务列表/看板里对每个任务各查一次（跨 SSH 隧道时 N+1 会被放大成数秒）。
    返回 {task_id: execution_dict_or_None}。"""
    from ..execution.service import _jobs
    ids = sorted({tid for tid in task_ids if tid is not None})
    result = {tid: None for tid in ids}
    if not ids:
        return result
    cols = [column for column in _SUMMARY_COLUMNS if column.key != 'payload']
    base = select(*cols,
        literal({}, type_=models.ExecutionRequest.payload.type).label('payload'),
        models.ExecutionRequest.result['progress'].label('progress')).where(
        models.ExecutionRequest.task_id.in_(ids),
        models.ExecutionRequest.stage.in_(['parse', 'submit', 'review', 'refresh']))
    if db.bind.dialect.name == 'postgresql':
        # DISTINCT ON (task_id) 取每个任务最新一条，单次查询
        subq = base.order_by(models.ExecutionRequest.task_id,
                             models.ExecutionRequest.created_at.desc(),
                             models.ExecutionRequest.id.desc()).distinct(models.ExecutionRequest.task_id)
        rows = db.execute(subq).all()
    else:
        # sqlite 无 DISTINCT ON：取全部按时间倒序，Python 侧每任务保留第一条
        rows_all = db.execute(base.order_by(models.ExecutionRequest.created_at.desc(),
                                            models.ExecutionRequest.id.desc())).all()
        seen = set()
        rows = []
        for r in rows_all:
            if r.task_id in seen:
                continue
            seen.add(r.task_id)
            rows.append(r)
    if not rows:
        return result
    jobs = _jobs(db, [r.job_id for r in rows])
    for r in rows:
        result[r.task_id] = _project_facts(r, jobs.get(r.job_id), None)['execution']
    return result


def _committed_review_result(db, task, request):
    """Finish only this execution's committed review; never evaluate a stale receipt."""
    saved = db.get(models.ExecutionRequest, request['id']) if request.get('id') else None
    result = (saved.result or {}) if saved else {}
    supplied = request.get('result') or {}
    if 'review_run_id' not in result and 'review_run_id' not in supplied:
        return None

    from ..execution.registry import current_job
    from ..execution.service import assert_current_execution
    lease = current_job.get()
    if saved is None or lease is None or lease['job_id'] != saved.job_id:
        raise RuntimeError('EXECUTION_LEASE_EXPIRED')
    assert_current_execution(db)
    if (saved.task_id != task.id or saved.stage != request['stage']
            or saved.input_version != request['input_version']
            or (saved.payload or {}).get('association_only')
            or type(result.get('review_run_id')) is not int
            or result.get('task_id') != task.id
            or result.get('input_hash') != input_fingerprint(task)
            or ('review_run_id' in supplied and any(supplied.get(key) != result.get(key)
                for key in ('review_run_id', 'task_id', 'input_hash')))):
        raise ValueError('INPUT_VERSION_CHANGED')
    review = db.get(models.BusinessReviewRun, result['review_run_id'])
    latest_id = db.scalar(select(models.BusinessReviewRun.id).where(
        models.BusinessReviewRun.task_id == task.id).order_by(models.BusinessReviewRun.id.desc()).limit(1))
    frozen = (saved.payload or {}).get('rule_settings_snapshot') or {}
    supplied_snapshot = request['payload'].get('rule_settings_snapshot') or {}
    receipt = ((review.decision_model or {}).get('rule_settings_snapshot') or {}) if review else {}
    if (review is None or review.task_id != task.id or review.id != latest_id
            or review.input_hash != result['input_hash'] or receipt.get('status') != 'recorded'
            or not frozen.get('snapshot_hash')
            or receipt.get('snapshot_hash') != frozen['snapshot_hash']
            or not _same_snapshot(frozen,receipt)
            or not _same_snapshot(frozen,supplied_snapshot)):
        raise ValueError('INPUT_VERSION_CHANGED')
    from ..rule_management.service import capture_snapshot
    if not _same_snapshot(frozen,capture_snapshot(db, (getattr(task,'association_data',None) or {}).get('_review_config', {}).get('rule_set_id', 'disbursement')),compare_context=False):
        raise ValueError('INPUT_VERSION_CHANGED')
    return deepcopy(result)


def _recoverable_save_error(exc):
    """Retry only explicit transaction/connection failures, never bad data or SQL."""
    if not isinstance(exc, (OperationalError, InterfaceError)):
        return False
    state = getattr(exc.orig, 'sqlstate', None) or getattr(exc.orig, 'pgcode', '') or ''
    return (exc.connection_invalidated or state.startswith('08')
            or state in {'40001', '40P01', '55P03'})


def _assert_save_retry(db, task, request):
    from ..execution.registry import current_job
    from ..execution.service import assert_current_execution
    from ..rule_management.service import capture_snapshot
    saved = db.get(models.ExecutionRequest, request['id'])
    lease = current_job.get()
    if saved is None or lease is None or saved.job_id != lease['job_id']:
        raise RuntimeError('EXECUTION_LEASE_EXPIRED')
    assert_current_execution(db)
    frozen = request['payload'].get('rule_settings_snapshot') or {}
    recorded = (saved.payload or {}).get('rule_settings_snapshot') or {}
    current = capture_snapshot(db, (getattr(task,'association_data',None) or {}).get('_review_config', {}).get('rule_set_id', 'disbursement'))
    if (saved.task_id != task.id or saved.stage != request['stage']
            or saved.input_version != request['input_version']
            or not frozen.get('snapshot_hash')
            or not _same_snapshot(frozen,recorded)
            or not _same_snapshot(frozen,current,compare_context=False)
            or any(row.get('review_model', 'deepseek-v4.1-flash') !=
                   frozen.get('review_model', 'deepseek-v4.1-flash') for row in (recorded, current))):
        raise ValueError('INPUT_VERSION_CHANGED')


def _same_snapshot(expected,actual,*,compare_context=True):
    """Old snapshots keep their contract; new definitions cannot share receipts."""
    return (expected.get('snapshot_hash')==actual.get('snapshot_hash')
            and expected.get('rule_set_id','disbursement')==actual.get('rule_set_id','disbursement')
            and ('definition_hash' not in expected or expected['definition_hash']==actual.get('definition_hash'))
            and (not compare_context or 'system_context' not in expected
                 or expected['system_context']==actual.get('system_context')))


def _execute_field_refresh(request):
    from .parsing_refresh import prepare_field_refresh_snapshot, persist_field_refresh, refresh_task_documents
    actor_id = request['payload'].get('actor_id')
    document_id = request['payload'].get('document_id')
    field_keys = request['payload'].get('field_keys') or []
    expected = request['input_version']
    with SessionLocal() as db:
        task = db.get(models.ReviewTask, request['task_id'])
        if task is None:
            raise ValueError('REVIEW_TASK_MISSING')
        task = lock_task_inputs(db, task)
        if input_fingerprint(task) != expected:
            raise ValueError('INPUT_VERSION_CHANGED')
        snapshot, digest, previous = prepare_field_refresh_snapshot(db, task)
        if digest != expected:
            raise ValueError('INPUT_VERSION_CHANGED')

    refreshed = refresh_task_documents(snapshot, actor_id=actor_id,
        resolve_with_ai=not request['payload'].get('cached_only'),
        document_id=document_id, field_keys=field_keys)
    with SessionLocal() as db:
        task, _ = persist_field_refresh(db, snapshot, digest, previous, actor_id, refreshed,
                                        execution_id=request['id'],
                                        cached_only=bool(request['payload'].get('cached_only')))
        result = {'task_id': task.id, 'task_code': task.task_code, 'fields_only': True,
            'changed_documents': refreshed['changed_documents'],
            'field_resolution': refreshed['field_resolution'], 'input_version': expected}
        store_result(db, request['id'], result)
        db.commit()
        return result


def _execute(request):
    # Import the existing orchestration only in a worker; never run AI on API acceptance.
    if request['payload'].get('fields_only'):
        return _execute_field_refresh(request)
    if request['payload'].get('association_only'):
        return _execute_association(request)
    from .orchestration import prepare_review_snapshot, evaluate_snapshot, persist_snapshot_review
    from ..execution.service import assert_current_execution
    actor_id = request['payload'].get('actor_id')
    expected = (request.get('result') or {}).get('input_hash') or request['input_version']
    with SessionLocal() as db:
        task = db.get(models.ReviewTask, request['task_id'])
        if task is None:
            raise ValueError('REVIEW_TASK_MISSING')
        task = lock_task_inputs(db, task)
        if input_fingerprint(task) != expected:
            raise ValueError('INPUT_VERSION_CHANGED')
        committed = _committed_review_result(db, task, request)
        if committed is not None:
            return committed
        snapshot, digest, previous = prepare_review_snapshot(db, task)
        field_resolution = None
        refreshed = None
        if request['stage'] == 'refresh':
            from .parsing_refresh import refresh_task_documents
            refreshed = refresh_task_documents(snapshot, actor_id=actor_id, resolve_with_ai=True,
                document_id=request['payload'].get('document_id'))
            field_resolution = refreshed['field_resolution']
        results, evaluation, field_resolution = evaluate_snapshot(snapshot, previous, actor_id,
            review_knowledge=deepcopy(request['payload'].get('review_knowledge')),
            field_resolution=field_resolution, change_scope=request['payload'].get('change_scope'),
            rule_snapshot=deepcopy(request['payload'].get('rule_settings_snapshot')))
        from ..execution.progress import report_progress
        report_progress('saving', '正在合并并保存本轮审核结果')
        # Only this live worker owns the detached AI result. Roll back a failed
        # save and retry it locally; never re-enter evaluation to save again.
        for save_attempt in range(3):
            try:
                if save_attempt:
                    task = lock_task_inputs(db, db.get(models.ReviewTask, request['task_id']))
                    committed = _committed_review_result(db, task, request)
                    if committed is not None:
                        return committed
                    _assert_save_retry(db, task, request)
                assert_current_execution(db)
                # Persistence consumes the mail plan and merges dispositions.
                # Keep the original evaluation intact across rolled-back saves.
                persist_snapshot_review(db, snapshot, digest, previous, results,
                    deepcopy(evaluation), actor_id, field_resolution=field_resolution)
                review = db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(
                    models.BusinessReviewRun.id.desc()).first()
                task.needs_recheck = False
                association = task.association_data or {}
                if association.get('status') == 'reviewing':
                    task.association_data = {**association, 'status':
                        'confirmed' if task.association_confirmation_required and association.get('confirmed') else 'saved'}
                # An assigned guarantee checker may continue reviewing the new result.
                # Other runs keep AI_REVIEWING until the maker submits review.
                _restore_checker_recheck(task, request['payload'])
                result = dict(task_id=task.id, task_code=task.task_code, review_run_id=review.id,
                              input_hash=review.input_hash)
                if refreshed:
                    result['changed_documents'] = refreshed['changed_documents']
                store_result(db, request['id'], result)
                db.commit()
                return result
            except DBAPIError as exc:
                db.rollback()
                if save_attempt == 2 or not _recoverable_save_error(exc):
                    raise
                logging.getLogger(__name__).warning('review_save_retry execution=%s attempt=%s error=%s',
                    request['id'], save_attempt + 2, type(exc).__name__)
                time.sleep(.25 * (save_attempt + 1))


def _execute_association(request):
    from types import SimpleNamespace
    from ..business_review.service import eager_load_verifications, input_fingerprint, lock_task_inputs
    from ..execution.service import assert_current_execution
    actor_id = request['payload'].get('actor_id')
    with SessionLocal() as db:
        task = db.get(models.ReviewTask, request['task_id'])
        if task is None:
            raise ValueError('REVIEW_TASK_MISSING')
        task = lock_task_inputs(db, task)
        if not task.association_confirmation_required or task.status == models.TaskStatus.COMPLETED:
            raise ValueError('ASSOCIATION_CONFIRMATION_NOT_AVAILABLE')
        eager_load_verifications(db, task)

        def snapshot(row):
            return SimpleNamespace(**{column.key: deepcopy(getattr(row, column.key))
                                      for column in row.__table__.columns})

        expected = input_fingerprint(task)
        detached = snapshot(task)
        detached.documents = []
        for document in task.documents:
            copied = snapshot(document)
            copied.field_verifications = [snapshot(item) for item in document.field_verifications]
            detached.documents.append(copied)
        db.commit()

    from .transaction_groups import resolve_groups
    receipt = resolve_groups(detached, run_models=True)
    with SessionLocal() as db:
        task = db.get(models.ReviewTask, request['task_id'])
        if task is None:
            raise ValueError('REVIEW_TASK_MISSING')
        task = lock_task_inputs(db, task)
        if input_fingerprint(task) != expected:
            raise ValueError('INPUT_VERSION_CHANGED')
        assert_current_execution(db)
        task.association_data = {
            **(task.association_data or {}), 'status': 'awaiting_confirmation', 'required': True, 'confirmed': False,
            'input_basis': receipt['input_basis'], 'receipt': receipt,
            'events': [],
        }
        task.needs_recheck = False
        task.status = models.TaskStatus.PENDING
        result = {'task_id': task.id, 'task_code': task.task_code,
                  'association_status': 'awaiting_confirmation',
                  'input_version': expected, 'association_input_basis': receipt['input_basis']}
        store_result(db, request['id'], result)
        db.commit()
        return result


def register_handlers():
    register_handler('review', _execute)
    register_handler('refresh', _execute)
