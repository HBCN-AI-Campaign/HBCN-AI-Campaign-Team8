"""Durable adapters around the existing rule/C1/SDK chain."""
from sqlalchemy import select

from .. import models
from ..database import SessionLocal
from ..execution.registry import register_handler
from ..execution.service import accept_execution, get_execution, retry_execution, store_result
from .service import eager_load_verifications, input_fingerprint, lock_task_inputs, persist_working_values


class IncompleteExecution(RuntimeError):
    pass


def enqueue_review(db, task, actor_id, *, advance_stage=False, stage='review', document_id=None):
    db.flush()
    eager_load_verifications(db, task)
    persist_working_values(task, actor_id)
    version = input_fingerprint(task)
    batch = f'task:{task.id}' + (f':doc:{document_id or "all"}' if stage == 'refresh' else '')
    row = accept_execution(db, owner_id=task.submitted_by or actor_id, stage=stage,
        task_id=task.id, batch_id=batch, input_version=version,
        payload={'actor_id': actor_id, 'advance_stage': advance_stage, 'document_id': document_id})
    current = get_execution(db, row.id, row.owner_id)
    if current['state'] == 'failed':
        retry_execution(db, row.id, row.owner_id)
    task.needs_recheck = True
    return row


def latest_execution(db, task_id):
    row = db.scalar(select(models.ExecutionRequest).where(models.ExecutionRequest.task_id == task_id,
        models.ExecutionRequest.stage.in_(['parse', 'submit', 'review', 'refresh']))
        .order_by(models.ExecutionRequest.created_at.desc(), models.ExecutionRequest.id.desc()).limit(1))
    return get_execution(db, row.id, row.owner_id)['execution'] if row else None


def _execute(request):
    # Import the existing orchestration only in a worker; never run AI on API acceptance.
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
        snapshot, digest, previous = prepare_review_snapshot(db, task)
        field_resolution = None
        refreshed = None
        if request['stage'] == 'refresh':
            from .parsing_refresh import refresh_task_documents
            refreshed = refresh_task_documents(snapshot, actor_id=actor_id, resolve_with_ai=True,
                document_id=request['payload'].get('document_id'))
            field_resolution = refreshed['field_resolution']
        results, evaluation, field_resolution = evaluate_snapshot(snapshot, previous, actor_id,
            field_resolution=field_resolution)
        assert_current_execution(db)
        persist_snapshot_review(db, snapshot, digest, previous, results, evaluation, actor_id,
            field_resolution=field_resolution)
        review = db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(
            models.BusinessReviewRun.id.desc()).first()
        task.needs_recheck = False
        # 四态设计：跑业务审核（含异步队列）只产出核对结果，不自动流转到「待复核」。
        # 任务保持 PENDING（因已有 check_results，对外派生为「智能审核中」）；
        # 只有初审人显式「提交终审」(submit-review) 才流转 TO_RECHECK 并指派复核者。
        result = dict(task_id=task.id, task_code=task.task_code, review_run_id=review.id,
                      input_hash=review.input_hash)
        if refreshed:
            result['changed_documents'] = refreshed['changed_documents']
        store_result(db, request['id'], result)
        db.commit()
        model = evaluation[1]
        errors = model.get('retryable') or (field_resolution or {}).get('errors')
        if errors or model.get('status') == 'not_configured':
            raise IncompleteExecution('AI_EXECUTION_INCOMPLETE')
        return result


def register_handlers():
    register_handler('review', _execute)
    register_handler('refresh', _execute)
