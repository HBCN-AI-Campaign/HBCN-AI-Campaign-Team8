"""Read saved review history through the task's existing read permissions."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from .. import models
from ..database import get_db
from ..security import get_current_user
from ..business_review.history import compare_runs
from .tasks import _get_task, _require_task_read

router = APIRouter(prefix='/api/tasks', tags=['review-history'])

@router.get('/{task_code}/business-review/history')
def history(task_code: str, db: Session=Depends(get_db), user=Depends(get_current_user)):
    task=_get_task(db,task_code); _require_task_read(task,user)
    rows=db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(models.BusinessReviewRun.id.desc()).all()
    return {'runs':[{'id':r.id,'created_at':r.created_at,'status':r.status,'input_hash':r.input_hash} for r in rows],
            'scope':'保存的审核结果，不包含历史原件快照。'}

@router.get('/{task_code}/business-review/history/compare')
def compare(task_code: str, before: int, after: int, db: Session=Depends(get_db), user=Depends(get_current_user)):
    task=_get_task(db,task_code); _require_task_read(task,user)
    rows=db.query(models.BusinessReviewRun).filter(models.BusinessReviewRun.task_id==task.id, models.BusinessReviewRun.id.in_([before,after])).all()
    runs={r.id:r for r in rows}
    if before==after or before not in runs or after not in runs: raise HTTPException(404,'所选审核轮次不存在')
    return compare_runs(runs[before],runs[after])
