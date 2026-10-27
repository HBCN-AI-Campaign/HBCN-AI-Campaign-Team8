"""Versioned review endpoints. Existing role checks remain mandatory."""
from __future__ import annotations

import json
import asyncio
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ReviewTask, Role, TaskStatus, User
from ..security import get_current_user, require_role
from ..business_review.adapter import document_sha256
from ..business_review.contracts import ReviewReport, summarize
from ..business_review.decision import supports_disposition
from ..business_review.graph import run_review
from ..business_review.durability import checkpoint_store, execution_lock, implementation_digest, RecoveryConflict
from ..business_review.service import current_run, make_snapshot
from ..business_review.storage import BusinessReviewAudit, BusinessReviewRun
from ..business_review.goods_review import GoodsReviewInput,validate_for_document

router=APIRouter(prefix="/api/tasks",tags=["business-review"])


def task_for(db, code, user):
    task=db.query(ReviewTask).filter_by(task_code=code).first()
    if not task:raise HTTPException(404,"任务不存在")
    if user.role!=Role.REVIEWER and task.submitted_by!=user.id:
        raise HTTPException(403,"无权访问该任务")
    return task


def output(row, *, stale=False):
    return {"id":row.id,"status":row.status,"revision":row.revision,"created_at":row.created_at,
            "input_digest":row.input_digest,"stale":stale,"report":row.report,"error":row.error}


async def execute_claimed(db, task, row, snapshot, user, previous_status, *, resume=False):
    """Execute one claimed revision; preserve reports across retry/failure.

    A revision is also the completion fence. A late worker must not publish over
    another attempt, disposition, or task version. Caller holds the execution lock.
    """
    run_id,revision,task_id=row.id,row.revision,task.id
    preserved=ReviewReport.model_validate(row.report).findings if row.report else None
    task.status=TaskStatus.AI_REVIEWING
    if not resume:
        db.add(BusinessReviewAudit(task_id=task_id,run_id=run_id,user_id=user.id,kind="run_started",
            reason="认领当前审核版本",data={"revision":revision,"input_digest":snapshot.digest,
                "implementation":implementation_digest()}))
    db.commit()
    try:
        async with checkpoint_store(db) as saver:
            report=await asyncio.wait_for(run_review(snapshot,preserved=preserved,checkpointer=saver,
                thread_id=f"{run_id}:{revision}",resume=resume),timeout=150)
        changed=db.query(BusinessReviewRun).filter_by(id=run_id,status="running",revision=revision).update(
            {"report":report.model_dump(mode="json"),"status":"completed","error":None},synchronize_session=False)
        if changed!=1:
            db.rollback()
            raise HTTPException(409,"审核运行版本已变化，本轮结果未覆盖新版本")
        db.add(BusinessReviewAudit(task_id=task_id,run_id=run_id,user_id=user.id,kind="run_completed",
            reason="当前审核运行完成",data={"revision":revision,"input_digest":snapshot.digest,
                                              "report":report.model_dump(mode="json")}))
        db.expire(task)
        if make_snapshot(db,task).digest==snapshot.digest:
            db.query(ReviewTask).filter_by(id=task_id,status=TaskStatus.AI_REVIEWING).update(
                {"status":TaskStatus.TO_RECHECK},synchronize_session=False)
        db.commit()
    except RecoveryConflict as exc:
        db.rollback()
        raise HTTPException(409,str(exc))
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        error="审核执行失败，当前版本不能完成；上轮报告保留供查阅，请检查服务后重试"
        changed=db.query(BusinessReviewRun).filter_by(id=run_id,status="running",revision=revision).update(
            {"status":"failed","error":error},synchronize_session=False)
        if changed==1:
            db.add(BusinessReviewAudit(task_id=task_id,run_id=run_id,user_id=user.id,kind="run_failed",
                reason=error,data={"revision":revision,"input_digest":snapshot.digest}))
            db.expire(task)
            if make_snapshot(db,task).digest==snapshot.digest:
                db.query(ReviewTask).filter_by(id=task_id,status=TaskStatus.AI_REVIEWING).update(
                    {"status":previous_status},synchronize_session=False)
            db.commit()
        else:db.rollback()
        raise HTTPException(503,error)
    db.refresh(row)
    db.expire(task)
    return output(row,stale=make_snapshot(db,task).digest!=snapshot.digest)


@router.get("/{code}/business-review")
def get_review(code:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    task=task_for(db,code,user)
    row,snapshot=current_run(db,task)
    if row:return {**output(row),"current_input_digest":snapshot.digest}
    previous=db.query(BusinessReviewRun).filter_by(task_id=task.id).order_by(BusinessReviewRun.created_at.desc()).first()
    result=output(previous,stale=True) if previous else {"status":"not_started","stale":False,"report":None}
    return {**result,"current_input_digest":snapshot.digest}


@router.post("/{code}/business-review/run")
async def start_review(code:str,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    with execution_lock(db,task.id):
        db.expire_all()
        return await start_locked(code,db,user)


async def start_locked(code,db,user):
    task=task_for(db,code,user)
    if str(getattr(task.status,"value",task.status))=="completed":
        raise HTTPException(409,"已归档任务不能重跑；请按业务流程重新建立审核版本")
    row,snapshot=current_run(db,task)
    if row and row.status!="failed":return output(row)
    previous_status=task.status
    if task.status==TaskStatus.NEED_SUPPLEMENT:raise HTTPException(409,"任务正在等待补件，请经办人补充材料后重新审核")
    if row:
        changed=db.query(BusinessReviewRun).filter_by(id=row.id,status="failed",revision=row.revision).update(
            {"status":"running","error":None,"revision":row.revision+1},synchronize_session=False)
        db.commit();db.refresh(row)
        if changed!=1:return output(row)
    else:
        row=BusinessReviewRun(id=str(uuid.uuid4()),task_id=task.id,input_digest=snapshot.digest,
                          created_by=user.id,snapshot=snapshot.model_dump(mode="json"),status="running")
        db.add(row)
        try:db.commit()
        except IntegrityError:
            db.rollback()
            found=db.query(BusinessReviewRun).filter_by(task_id=task.id,input_digest=snapshot.digest).one()
            return output(found)
    return await execute_claimed(db,task,row,snapshot,user,previous_status)


class RetryReview(BaseModel):
    model_config=ConfigDict(extra="forbid")
    input_digest: str
    revision: int=Field(ge=1)
    reason: str=Field(min_length=10,max_length=4000)

    @field_validator("reason")
    @classmethod
    def meaningful(cls,value):
        if len(value.strip())<10:raise ValueError("请说明重试原因，至少10个字符")
        return value.strip()


@router.post("/{code}/business-review/retry")
async def retry_review(code:str,payload:RetryReview,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    with execution_lock(db,task.id):
        db.expire_all()
        return await retry_locked(code,payload,db,user)


async def retry_locked(code,payload,db,user):
    task=task_for(db,code,user)
    if task.status in (TaskStatus.COMPLETED,TaskStatus.NEED_SUPPLEMENT):
        raise HTTPException(409,"已归档或等待补件的任务不能重试未决项")
    row,snapshot=current_run(db,task)
    if not row or row.input_digest!=payload.input_digest or row.revision!=payload.revision or row.status!="completed" or not row.report:
        raise HTTPException(409,"材料或审核版本已变化，或审核仍在运行；请刷新后重试")
    report=ReviewReport.model_validate(row.report)
    targets=[f.id for f in report.findings if f.status=="pending"]
    if not targets:raise HTTPException(409,"当前没有待处理项，无需重试；确定性差异需纠正或补证")
    previous_status=task.status
    changed=db.query(BusinessReviewRun).filter_by(id=row.id,status="completed",revision=payload.revision).update(
        {"status":"running","error":None,"revision":payload.revision+1},synchronize_session=False)
    if changed!=1:
        db.rollback()
        raise HTTPException(409,"其他审核人员已开始重试或更新结论，请刷新")
    db.add(BusinessReviewAudit(task_id=task.id,run_id=row.id,user_id=user.id,kind="retry_started",reason=payload.reason,
        data={"previous_revision":payload.revision,"revision":payload.revision+1,"input_digest":snapshot.digest,
              "previous_report":report.model_dump(mode="json"),"target_ids":targets}))
    db.commit();db.refresh(row)
    return await execute_claimed(db,task,row,snapshot,user,previous_status)


class RecoverReview(RetryReview):
    mode: Literal["resume","restart"]="resume"


@router.post("/{code}/business-review/recover")
async def recover_review(code:str,payload:RecoverReview,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    # A hard lock being available, not age/timeout, establishes no live executor.
    with execution_lock(db,task.id):
        db.expire_all();task=task_for(db,code,user)
        row,snapshot=current_run(db,task)
        if task.status!=TaskStatus.AI_REVIEWING or not row or row.status!="running" or row.revision!=payload.revision or row.input_digest!=payload.input_digest:
            raise HTTPException(409,"任务、材料或审核版本已变化，不能恢复；请刷新")
        started=db.query(BusinessReviewAudit).filter_by(run_id=row.id,kind="run_started").all()
        owned=next((a for a in started if a.data.get("revision")==row.revision),None)
        if not owned:
            raise HTTPException(409,"该历史运行未登记执行锁与检查点版本；须先由运维停机核对，不能直接接管")
        if payload.mode=="resume" and owned.data.get("implementation")!=implementation_digest():
            raise HTTPException(409,"审核实现已变化，请选择从头重审；旧检查点不能继续执行")
        old_revision=row.revision
        data={"revision":old_revision,"input_digest":snapshot.digest,"mode":payload.mode}
        if payload.mode=="restart":
            data.update(previous_revision=old_revision,previous_report=row.report)
            changed=db.query(BusinessReviewRun).filter_by(id=row.id,status="running",revision=old_revision).update(
                {"revision":old_revision+1,"report":None,"error":None},synchronize_session=False)
            if changed!=1:
                db.rollback();raise HTTPException(409,"审核版本已变化，请刷新")
            data["revision"]=old_revision+1
        db.add(BusinessReviewAudit(task_id=task.id,run_id=row.id,user_id=user.id,kind="recovery_requested",
            reason=payload.reason,data=data))
        db.commit();db.refresh(row)
        return await execute_claimed(db,task,row,snapshot,user,TaskStatus.TO_RECHECK,resume=payload.mode=="resume")


class Disposition(BaseModel):
    input_digest: str
    revision: int = Field(ge=1)
    finding_id: str
    decision: Literal["pass", "fail", "not_applicable"]
    reason: str = Field(min_length=10,max_length=4000)
    evidence_refs: list[str]=Field(min_length=1,max_length=20)

    @field_validator("reason")
    @classmethod
    def meaningful(cls,value):
        if len(value.strip())<10:raise ValueError("请说明可复核的处置依据，至少10个字符")
        return value.strip()


@router.post("/{code}/business-review/dispose")
def dispose(code:str,payload:Disposition,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    if str(getattr(task.status,"value",task.status))=="completed":raise HTTPException(409,"已归档任务不能改判")
    row,snapshot=current_run(db,task)
    if not row or row.status!="completed" or not row.report or row.input_digest!=payload.input_digest:raise HTTPException(409,"材料版本已变化或审核仍在运行，请刷新后处置")
    report=ReviewReport.model_validate(row.report)
    found=next((f for f in report.findings if f.id==payload.finding_id),None)
    if not found:raise HTTPException(404,"审核项不存在")
    if found.status=="fail" and found.lane=="rule":
        raise HTTPException(409,"确定性差异不能直接豁免，请纠正材料或补充事实后重新审核")
    if not supports_disposition(snapshot,found,payload.evidence_refs,payload.decision):
        raise HTTPException(422,"请引用本项完整且已核对的事实；缺失事实或外部核验需先补充并重跑，不能引用无关字段放行")
    old=found.model_dump(mode="json")
    found.original_status=found.original_status or found.status
    found.status=payload.decision
    found.lane="human"
    found.reason=payload.reason
    found.evidence=[e for d in snapshot.documents for e in d.sources.values() if e.ref in payload.evidence_refs]
    found.notes.append(f"人工处置：用户{user.id}，原判留存审计")
    updated=summarize(snapshot,report.findings,report.trace)
    # Atomic revision comparison prevents two reviewers overwriting each other's disposition.
    changed=db.query(BusinessReviewRun).filter_by(id=row.id,status="completed",revision=payload.revision).update(
        {"report":updated.model_dump(mode="json"),"revision":payload.revision+1},synchronize_session=False)
    if changed!=1:
        db.rollback()
        raise HTTPException(409,"结论已被其他审核人员更新，请刷新后再处置")
    db.add(BusinessReviewAudit(task_id=task.id,run_id=row.id,user_id=user.id,kind="disposition",
                              reason=payload.reason,data={"before":old,"after":found.model_dump(mode="json"),"evidence_refs":payload.evidence_refs}))
    db.commit()
    db.refresh(row)
    return output(row)


class Correction(BaseModel):
    input_digest: str
    doc_code: str
    field: str = Field(min_length=1,max_length=80)
    value: Any
    reason: str = Field(min_length=10,max_length=4000)
    page: int=Field(ge=1,le=10000,strict=True)
    quote: str=Field(min_length=1,max_length=4000)

    @field_validator("quote")
    @classmethod
    def meaningful_quote(cls,value):
        if not value.strip():raise ValueError("请填写可复核的原件对应文字")
        return value.strip()


@router.post("/{code}/business-review/correct")
def correct(code:str,payload:Correction,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    with execution_lock(db,task.id):
        db.expire_all()
        return correct_locked(code,payload,db,user)


def correct_locked(code,payload,db,user):
    task=task_for(db,code,user)
    if str(getattr(task.status,"value",task.status))=="completed":raise HTTPException(409,"已归档任务不能更正")
    if task.status==TaskStatus.AI_REVIEWING:raise HTTPException(409,'请先完成或恢复当前审核，再更正材料')
    snapshot=make_snapshot(db,task)
    if snapshot.digest!=payload.input_digest:raise HTTPException(409,"材料版本已变化，请刷新后更正")
    doc=next((d for d in task.documents if d.doc_code==payload.doc_code),None)
    digest=document_sha256(doc.pdf_file) if doc else None
    if not doc or not digest:raise HTTPException(422,"需要关联可读取的真实原件，才能核对更正")
    review_doc=next(d for d in snapshot.documents if d.doc_code==doc.doc_code)
    if not review_doc.page_count or payload.page>review_doc.page_count:
        raise HTTPException(422,"更正依据须对应当前可读取原件的实际页码")
    if payload.field.startswith("_"):raise HTTPException(422,"不能通过字段更正修改解析凭据")
    try:
        encoded=json.dumps(payload.value,allow_nan=False)
        if len(encoded)>10000:raise ValueError()
    except (ValueError,TypeError):raise HTTPException(422,"字段值无效或过长")
    if len(payload.reason.strip())<10:raise HTTPException(422,"更正理由至少10个非空白字符")
    if payload.field=="trade_terms_scope":
        from ..business_review.trade_terms import validate_scope
        try:
            if review_doc.type_code not in {"COMMERCIAL_CONTRACT","COMMERCIAL_ORDER","PROFORMA_INVOICE"} or not review_doc.page_count or payload.page>review_doc.page_count:
                raise ValueError()
            if not payload.quote.strip():raise ValueError()
            validate_scope(payload.value,review_doc)
        except (ValueError,TypeError):raise HTTPException(422,"条款核读记录无效，请刷新并核对当前原件") from None
    aid=str(uuid.uuid4())
    old=(doc.fields or {}).get(payload.field)
    doc.fields={**(doc.fields or {}),payload.field:payload.value}
    doc.field_sources={**(doc.field_sources or {}),payload.field:{"page":payload.page,"quote":payload.quote,
                                                               "review_audit_id":aid}}
    db.add(BusinessReviewAudit(id=aid,task_id=task.id,user_id=user.id,kind="field_correction",reason=payload.reason.strip(),
                              data={"doc_code":doc.doc_code,"field":payload.field,"before":old,"after":payload.value,
                                    "previous_digest":snapshot.digest,"page":payload.page,"quote":payload.quote,
                                    "pdf_file":doc.pdf_file,"file_sha256":digest}))
    db.commit()
    return {"audit_id":aid,"requires_rerun":True,"input_digest":make_snapshot(db,task).digest}


class TermsScopeReview(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    input_digest:str
    doc_code:str
    all_pages_checked:bool
    references:Literal["none","included","missing"]
    clauses:str=Field(min_length=1,max_length=3000)
    page:int=Field(ge=1)
    quote:str=Field(min_length=1,max_length=4000)
    reason:str=Field(min_length=10,max_length=4000)


@router.post("/{code}/business-review/terms-scope")
def review_terms_scope(code:str,payload:TermsScopeReview,db:Session=Depends(get_db),
                       user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    snapshot=make_snapshot(db,task)
    doc=next((d for d in snapshot.documents if d.doc_code==payload.doc_code),None)
    if not doc or doc.type_code not in {"COMMERCIAL_CONTRACT","COMMERCIAL_ORDER","PROFORMA_INVOICE"} or not doc.page_count:
        raise HTTPException(422,"请先关联可读取的合同、订单或发票原件")
    if payload.page>doc.page_count:raise HTTPException(422,"核读页码超过当前原件的实际页数")
    value={"file_sha256":doc.file_sha256,"page_count":doc.page_count,
           "all_pages_checked":payload.all_pages_checked,"references":payload.references,"clauses":payload.clauses}
    return correct(code,Correction(input_digest=payload.input_digest,doc_code=payload.doc_code,
        field="trade_terms_scope",value=value,page=payload.page,quote=payload.quote,reason=payload.reason),db,user)


@router.get("/{code}/business-review/audit")
def audit(code:str,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    return [{"id":a.id,"user_id":a.user_id,"kind":a.kind,"reason":a.reason,"data":a.data,"created_at":a.created_at}
            for a in db.query(BusinessReviewAudit).filter_by(task_id=task.id).order_by(BusinessReviewAudit.created_at).all()]


@router.get('/{code}/business-review/goods')
def goods_context(code:str,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    from ..business_review.trade_goods import GOODS_DOCUMENTS,META
    task=task_for(db,code,user);snapshot=make_snapshot(db,task)
    result=[]
    for doc in snapshot.documents:
        if doc.type_code not in GOODS_DOCUMENTS or not doc.file_sha256 or not doc.page_count:continue
        meta=doc.fields.get(META) or {}
        audit=db.get(BusinessReviewAudit,meta.get('audit_id')) if meta.get('audit_id') else None
        active=bool(audit and audit.task_id==task.id and audit.kind=='goods_review' and meta.get('status')=='ready')
        original=next(d for d in task.documents if d.doc_code==doc.doc_code)
        result.append(dict(doc_code=doc.doc_code,type_code=doc.type_code,pdf_file=original.pdf_file,
            file_sha256=doc.file_sha256,page_count=doc.page_count,verification='reviewer' if active else 'unreviewed',
            review=audit.data['review'] if active else None))
    return dict(input_digest=snapshot.digest,documents=result)


@router.post('/{code}/business-review/goods')
def review_goods(code:str,payload:GoodsReviewInput,db:Session=Depends(get_db),user:User=Depends(require_role(Role.REVIEWER))):
    task=task_for(db,code,user)
    with execution_lock(db,task.id):
        db.expire_all();task=task_for(db,code,user)
        if task.status not in {TaskStatus.PENDING,TaskStatus.TO_RECHECK}:
            raise HTTPException(409,'请先完成当前审核或补件；已归档任务不能核读货物表')
        snapshot=make_snapshot(db,task)
        if snapshot.digest!=payload.input_digest:raise HTTPException(409,'材料版本已变化，请刷新后核读')
        document=next((d for d in snapshot.documents if d.doc_code==payload.doc_code),None)
        try:
            if document is None:raise ValueError('当前单据不存在')
            validate_for_document(payload,document)
            if len(payload.model_dump_json())>1_000_000:raise ValueError('整表核读内容过长，请拆分原件后补件')
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        original=next(d for d in task.documents if d.doc_code==payload.doc_code)
        aid=str(uuid.uuid4());first=payload.rows[0].cells['description'][0]
        data=dict(doc_code=payload.doc_code,field='line_items',before=original.fields.get('line_items'),
            after=payload.values,previous_digest=snapshot.digest,page=first.page,quote=first.quote,
            pdf_file=original.pdf_file,file_sha256=document.file_sha256,review=payload.model_dump(mode='json'))
        original.fields={**original.fields,'line_items':payload.values}
        original.field_sources={**(original.field_sources or {}),'line_items':dict(page=first.page,quote=first.quote,review_audit_id=aid)}
        task.needs_recheck=True
        db.add(BusinessReviewAudit(id=aid,task_id=task.id,user_id=user.id,kind='goods_review',reason=payload.reason.strip(),data=data))
        try:db.commit()
        except Exception:
            db.rollback();raise
        return dict(audit_id=aid,requires_rerun=True,input_digest=make_snapshot(db,task).digest)
