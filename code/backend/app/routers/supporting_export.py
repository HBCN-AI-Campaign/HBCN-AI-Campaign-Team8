"""Download supporting summaries through the same task ownership boundary."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .. import models
from ..assistant_service import task_for_user
from ..business_review.read_digest import input_digest_for_display
from ..business_review.service import eager_load_verifications, latest_review_run
from ..database import get_db
from ..security import require_role
from ..supporting_export import build_supporting_workbook

router=APIRouter(prefix='/api/tasks',tags=['supporting-export'])


@router.get('/{task_code}/supporting-materials.xlsx')
def export_supporting_materials(task_code: str, db: Session=Depends(get_db),
    user: models.User=Depends(require_role(models.Role.OPERATOR,models.Role.REVIEWER))):
    task=task_for_user(db,user,task_code)
    if task is None:
        raise HTTPException(404,'任务不存在或无权访问')
    digest=input_digest_for_display(db,task)
    run=latest_review_run(db,task.id)
    eager_load_verifications(db,task)
    try:
        content,version=build_supporting_workbook(task,run,digest)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None
    if input_digest_for_display(db,task)!=digest:
        raise HTTPException(409,'材料在导出期间发生变化，请刷新后重试')
    label = '当前审核' if version['is_current'] else '当前材料未审'
    name=f'材料明细-{task.task_code}-{label}-{run.id if run else "not-run"}.xlsx'
    return Response(content,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name,safe=''),
                 'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
                 'X-Review-Is-Current':str(version['is_current']).lower()})
