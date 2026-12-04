"""Parsing-run API; only operators upload and only the owner reads results."""
from pathlib import Path
import hashlib
import json
import shutil
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..config import UPLOAD_DIR
from ..models import Role, User
from ..database import get_db
from ..security import get_current_user
from ..security import require_role
from ..parsing.config import get_settings
from ..parsing import jobs
from ..schemas import FacilityContextIn

router=APIRouter(prefix="/api/parsing",tags=["parsing"])


async def save_uploads(files,owner_id):
    cfg=get_settings()
    if not 0<len(files)<=cfg.max_files: raise HTTPException(400,"文件数量超限")
    batch=uuid.uuid4().hex
    folder=UPLOAD_DIR/batch
    folder.mkdir(parents=True,exist_ok=False)
    try:
        return await _save_batch(files,folder,batch,cfg,owner_id)
    except Exception:
        _remove_batch(folder)
        raise


def _remove_batch(folder):
    target=folder.resolve()
    if target.parent!=UPLOAD_DIR.resolve() or len(target.name)!=32 or any(c not in '0123456789abcdef' for c in target.name):
        raise ValueError('INVALID_UPLOAD_CLEANUP_PATH')
    if target.is_dir():shutil.rmtree(target)


async def _save_batch(files,folder,batch,cfg,owner_id):
    saved=[];total=0
    for i,f in enumerate(files):
        original=f.filename or f"document-{i+1}.pdf"
        extension=Path(original).suffix.lower()
        if extension not in {".pdf",".png",".jpg",".jpeg",".webp"}:
            raise HTTPException(400,"请上传 PDF 或图片；其他格式请先转成 PDF")
        name=f"{i+1:02d}-{uuid.uuid4().hex[:12]}{extension}"
        dest=folder/name
        size=0; digest=hashlib.sha256()
        with dest.open("wb") as target:
            while chunk:=await f.read(1024*1024):
                size+=len(chunk);total+=len(chunk)
                if size>cfg.max_file_bytes or total>cfg.max_batch_bytes:
                    raise HTTPException(413,"上传文件体积超限")
                target.write(chunk)
                digest.update(chunk)
        if not size: raise HTTPException(400,"文件不能为空")
        saved.append(dict(filename=original,path=str(dest),pdf_url=f"uploads/{batch}/{name}",
                          source_sha256=digest.hexdigest()))
    (folder/'.owner.json').write_text(json.dumps({'owner_id':owner_id}),encoding='utf-8')
    return saved


@router.post("/runs",status_code=202)
async def create_run(
    files: list[UploadFile] = File(...),
    document_types: str | None = Form(default=None),
    create_task: bool = Form(default=False),
    upload_id: str | None = Form(default=None, pattern=r'^[a-f0-9]{32}$'),
    customer_no: str | None = Form(default=None),
    customer_name_zh: str | None = Form(default=None),
    customer_name_en: str | None = Form(default=None),
    association_confirmation_required: bool = Form(default=True),
    fresh_ai: bool = Form(default=False),
    require_cached_ocr: bool = Form(default=False),
    rule_set_id: str = Form(default='disbursement'),
    assistant_fill_enabled: bool = Form(default=False),
    privacy_enabled: bool = Form(default=False),
    user: User = Depends(require_role(Role.OPERATOR)),
    db: Session = Depends(get_db),
):
    # Direct Python callers omit FastAPI Form dependency resolution.
    fresh_ai = fresh_ai is True
    require_cached_ocr = require_cached_ocr is True
    rule_set_id = rule_set_id if isinstance(rule_set_id, str) else 'disbursement'
    from ..business_review.review_configuration import freeze_config
    try:
        review_config = freeze_config(db, rule_set_id, assistant_fill_enabled is True, privacy_enabled is True)
    except (ValueError, LookupError) as exc:
        raise HTTPException(400, str(exc)) from None
    from ..parsing.classification import parse_selections
    from ..parsing.review_registry import use_definition
    try:
        with use_definition(review_config.get('definition')):
            selections=parse_selections(document_types,len(files))
    except ValueError as exc:raise HTTPException(400,str(exc)) from None
    is_guarantee = rule_set_id in {'guarantee_corporate', 'guarantee_personal'}
    if create_task and not is_guarantee and not all(value and value.strip() for value in
            (customer_no, customer_name_zh, customer_name_en)):
        raise HTTPException(400, '上传前请完整填写本次客户号和中英文名称')
    saved=await save_uploads(files,user.id)
    for item,selection in zip(saved,selections):
        if selection.type_code:
            item['type_code']=selection.type_code
            item['classification']=dict(method='operator_selected',type_code=selection.type_code,
                reason=selection.reason,selected_by=user.id,selected_at=jobs.now())
    if fresh_ai or require_cached_ocr:
        from ..parsing.cache import ResultCache
        from ..parsing.config import get_settings
        cache=ResultCache(root_dir=get_settings().result_cache_dir or None)
        for item in saved:
            item['parsing_options']={'fresh_ai':bool(fresh_ai or require_cached_ocr),
                                     'require_cached_ocr':require_cached_ocr}
            if require_cached_ocr:
                try:cache.require_ocr_pages(item['path'])
                except jobs.ParseError:
                    _remove_batch(Path(saved[0]['path']).parent)
                    raise HTTPException(409,detail={'code':'OCR_CACHE_REQUIRED_MISSING_OR_INCOMPLETE',
                        'message':'完整OCR缓存未就绪，本批未排队且未调用OCR。'}) from None
    # Source facts only, never a second queued/running/completed status store.
    folder=Path(saved[0]['path']).parent
    try:
        (folder/'.manifest.json').write_text(json.dumps({
            'owner_id':user.id,'batch_id':folder.name,'saved_at':jobs.now(),
            'uploads':[{key:value for key,value in item.items() if key!='path'} for item in saved],
        },ensure_ascii=False),encoding='utf-8')
    except OSError:
        _remove_batch(folder)  # No acceptance transaction has started yet.
        raise HTTPException(503,detail={'code':'ORIGINAL_MANIFEST_SAVE_FAILED',
            'message':'原件清单保存失败，本批材料尚未受理。'}) from None
    # A lost commit response does not prove rollback. Preserve saved originals and
    # their manifest for reconciliation; never delete an accepted worker's input.
    try:
        kwargs={'create_task':create_task}
        if rule_set_id != 'disbursement' or assistant_fill_enabled is True or privacy_enabled is True:
            kwargs['review_config'] = review_config
        if upload_id is not None:kwargs['upload_id']=upload_id
        if create_task:
            kwargs['task_input'] = {
                'customer_no': (customer_no or '').strip() or None,
                'customer_name_zh': (customer_name_zh or '').strip() or None,
                'customer_name_en': (customer_name_en or '').strip() or None,
                'association_confirmation_required': association_confirmation_required,
            }
            if 'review_config' in kwargs:
                kwargs['task_input']['review_config'] = review_config
        run_id=await run_in_threadpool(jobs.submit,saved,user.id,**kwargs)
    except (OSError,jobs.ParseError):
        raise HTTPException(503,detail={'code':'ORIGINAL_STORAGE_UNAVAILABLE',
            'message':'已保存原件暂不可读取，材料保留；请检查存储后继续。'}) from None
    except ValueError:
        raise HTTPException(409,'上传编号已关联其他材料，请先核对我的待办中的原任务。') from None
    accepted=await run_in_threadpool(jobs.read_run,run_id,user.id)
    return dict(run_id=run_id,state=accepted['state'],task_code=accepted.get('task_code'),
        execution=accepted.get('execution'),task_execution=accepted.get('task_execution'))


@router.get('/runs')
def list_runs(db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    from ..parsing.task_submission import list_runs as summaries
    return summaries(user, db)


@router.post('/runs/{run_id}/task',status_code=202)
def continue_task(run_id:str,user:User=Depends(require_role(Role.OPERATOR)),db:Session=Depends(get_db)):
    from ..parsing.task_submission import request_task
    try:
        run=request_task(run_id,user.id,db=db)
        db.commit()
    except FileNotFoundError:
        db.rollback()
        raise HTTPException(404,'解析任务不存在') from None
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409,str(exc)) from None
    except SQLAlchemyError as exc:
        db.rollback()
        raise jobs._database_unavailable(exc) from None
    except Exception:
        db.rollback()
        raise
    return {key:run.get(key) for key in ('run_id','state','task_code','task_state',
        'execution','task_execution','task_error','task_error_code')}


@router.get("/runs/{run_id}")
def get_run(run_id:str,user:User=Depends(require_role(Role.OPERATOR)),db:Session=Depends(get_db)):
    try: run=jobs.read_run(run_id,user.id,db=db)
    except (FileNotFoundError,ValueError,KeyError): raise HTTPException(404,"解析任务不存在") from None
    if run.get('result') is not None:
        from ..parsing.facility import analyze_facility, task_facility_request
        from ..models import ParsingTaskSubmission
        mapping = db.get(ParsingTaskSubmission, run_id)
        task_request = task_facility_request(mapping.task) if mapping else None
        run['result']['facility_context']=analyze_facility(run['result'].get('documents', []), task_request=task_request)
        if any(d['type_code']=='FACILITY_LETTER' for d in run['result'].get('documents', [])) and run['result']['facility_context']['status']!='ready':
            run['result']['status']='needs_review'
    return {k:v for k,v in run.items() if k not in {"owner_id","process","task_process"}}


@router.post('/facility-context')
def check_facility_context(payload:FacilityContextIn,user:User=Depends(require_role(Role.OPERATOR))):
    from types import SimpleNamespace
    from ..parsing.facility import analyze_facility,verified_dtos
    documents=[]
    try:
        for doc in payload.documents:
            fields,_=jobs.verified_document(doc,user.id)
            documents.append(SimpleNamespace(doc_code=doc.doc_code,type_code=doc.type_code,fields=fields))
        return analyze_facility(verified_dtos(documents),
            payload.facility_selection.model_dump() if payload.facility_selection else None,
            payload.model_dump(mode='json', include={'borrower','customer_name_zh','customer_name_en','drawdown_currency','drawdown_amount'}))
    except FileNotFoundError:raise HTTPException(404,'解析凭据不存在') from None
    except ValueError as exc:raise HTTPException(400,str(exc)) from None
