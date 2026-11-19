"""Submission/list adapters; execution authority lives in the shared PG queue."""
from copy import deepcopy

from sqlalchemy.exc import SQLAlchemyError

from ..models import Role
from . import jobs


def request_task(run_id,owner_id,*,db=None):
    """Continue the durable stage; a supplied Session's caller owns its transaction."""
    from ..models import ExecutionRequest
    try:
        if db is None:
            with jobs._sessions()() as session:
                request_task(run_id,owner_id,db=session)
                session.commit()
                return jobs._service().get_execution(session,run_id,owner_id)
        service=jobs._service()
        run=service.get_execution(db,run_id,owner_id)
        request=db.get(ExecutionRequest,run_id)
        if request is None or request.stage!='parse':
            raise FileNotFoundError
        if run.get('state') in {'failed','interrupted'}:
            service.retry_execution(db,run_id,owner_id)
            db.flush()
            return service.get_execution(db,run_id,owner_id)
        if run.get('task_code') and run.get('state') in {'queued','running'}:
            return run  # A repeated retry observes the same accepted parse job.
        if run.get('state')!='completed':
            raise ValueError('材料尚未完成解析，请查看当前处理进度')
        if run.get('task_code'):
            active=run.get('task_execution') or {}
            if active.get('status')=='failed':
                service.retry_execution(db,active['id'],owner_id)
                db.flush()
                return service.get_execution(db,run_id,owner_id)
            return run
        child=(db.query(ExecutionRequest).filter_by(owner_id=owner_id,stage='submit',
            batch_id=request.batch_id,input_version=request.input_version).first())
        if child is not None:
            current=service.get_execution(db,child.id,owner_id)
            if current.get('state') in {'failed','interrupted'}:
                service.retry_execution(db,child.id,owner_id)
        else:
            service.accept_execution(db,owner_id=owner_id,stage='submit',
                batch_id=request.batch_id,input_version=request.input_version,
                payload={'parse_run_id':run_id,'parent_execution_id':run_id},
                task_id=request.task_id)
        db.flush()
        return service.get_execution(db,run_id,owner_id)
    except SQLAlchemyError as exc:
        raise jobs._database_unavailable(exc) from None
    except LookupError:
        raise FileNotFoundError from None


def list_runs(user,db):
    """Read durable parse requests only; never scan JSON to infer live work."""
    try:
        runs=jobs._service().list_executions(db,owner_id=user.id if user.role==Role.OPERATOR else None,
            stage='parse')
        from ..models import ReviewTask
        hidden = {code for (code,) in db.query(ReviewTask.task_code).filter(
            ReviewTask.association_data['_deleted'].as_boolean().is_(True)).all()}
        rows=[]
        for run in runs:
            if run.get('task_code') in hidden:
                continue
            if run.get('execution',{}).get('stage')!='parse':
                continue
            if not (run.get('create_task') or run.get('task_code') or run.get('task_execution')):
                continue  # Existing standalone parsing/supplement visibility.
            rows.append({key:deepcopy(run.get(key)) for key in
                ('id','state','task_state','task_code','create_task','filenames',
                 'created_at','updated_at','progress','detail','error','error_detail',
                 'task_error','task_error_code','execution','task_execution')})
        return sorted(rows,key=lambda row:row.get('created_at') or '',reverse=True)
    except SQLAlchemyError as exc:
        raise jobs._database_unavailable(exc) from None
