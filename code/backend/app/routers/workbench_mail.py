"""Formal mail commands; no chat write, sending or alternate task permissions."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from .. import models
from ..assistant_service import task_for_user
from ..database import get_db
from ..security import get_current_user
from .. import workbench_mail_service as service
from ..workbench_mail_models import WorkbenchMailVersion, WorkbenchMailReview

router = APIRouter(prefix='/api/tasks', tags=['workbench-mail'])


class MailVersionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version_id: int | None
    expected_review_run_id: int | None
    expected_task_input_hash: str


class MailSaveInput(MailVersionInput):
    recipient: str = Field(max_length=4000)
    subject: str = Field(min_length=1, max_length=4000)
    body: str = Field(min_length=1, max_length=200000)
    language: Literal['zh', 'en'] = 'zh'

    @field_validator('subject', 'body')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('邮件主题与正文不能为空')
        return value


class MailReviewInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version_id: int = Field(gt=0)
    expected_review_run_id: int = Field(gt=0)
    findings_hash: str


def _task(db, user, code):
    task = task_for_user(db, user, code)
    if task is None:
        raise HTTPException(404, 'case不存在或无权查看。')
    return task


@router.get('/{task_code}/mail')
def get_mail(task_code: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return service.mail_response(db, _task(db, user, task_code), user)


@router.get('/{task_code}/mail/versions/{version_id}')
def get_version(task_code: str, version_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    task = _task(db, user, task_code)
    row = db.query(WorkbenchMailVersion).filter_by(task_id=task.id, id=version_id).first()
    if row is None:
        raise HTTPException(404, '邮件版本不存在。')
    reviews = db.query(WorkbenchMailReview).filter_by(task_id=task.id, version_id=row.id).order_by(WorkbenchMailReview.id).all()
    return {**service._version_out(row), 'reviews': [{key: getattr(review, key) for key in (
        'id', 'actor_id', 'created_at', 'version_id', 'review_run_id', 'input_hash', 'findings_hash')} for review in reviews]}


@router.put('/{task_code}/mail')
def save_mail(task_code: str, payload: MailSaveInput, db: Session = Depends(get_db), user=Depends(get_current_user)):
    task = _task(db, user, task_code)
    service.save_mail(db, task, user, payload)
    db.commit()
    return service.mail_response(db, task, user)


@router.post('/{task_code}/mail/review')
def review_mail(task_code: str, payload: MailReviewInput, db: Session = Depends(get_db), user=Depends(get_current_user)):
    task = _task(db, user, task_code)
    service.review_mail(db, task, user, payload)
    db.commit()
    return service.mail_response(db, task, user)


@router.post('/{task_code}/mail/sync')
def sync_mail(task_code: str, payload: MailVersionInput, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != models.Role.OPERATOR:
        raise HTTPException(403, '仅maker可从正式邮件入口重试流程内同步。')
    task = service.mutable_task(db, _task(db, user, task_code))
    _, _, run = service._assert_expected(db, task, payload.expected_version_id, payload.expected_review_run_id)
    if run is None or not service.is_current(run, task):
        raise HTTPException(409, '尚无当前有效审核结果，不能同步邮件。')
    if payload.expected_task_input_hash != service.input_fingerprint(task):
        raise HTTPException(409, '材料已变化，请刷新后重试。')
    base = service.prepare_mail_snapshot(db, task)
    findings = service.current_configuration_findings(db, run.findings)
    digest = service.input_fingerprint(task)
    db.commit()  # No transaction or row lock is held during the external SDK request.
    planned = service.plan_mail_update(base, findings)
    task = service.mutable_task(db, _task(db, user, task_code))
    _, _, run = service._assert_expected(db, task, payload.expected_version_id, payload.expected_review_run_id)
    if service.input_fingerprint(task) != digest:
        raise HTTPException(409, '同步期间材料已变化，旧补丁未应用。')
    service.apply_planned_update(db, task, run, planned, user.id)
    db.commit()
    return service.mail_response(db, task, user)
