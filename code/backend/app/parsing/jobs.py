"""Parsing adapters for the single durable execution service.

Execution state belongs to PostgreSQL/Procrastinate. Original files and cached
parse evidence remain independent durable artifacts; no API process runs a worker.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import uuid

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from .contracts import ParseError
from .pipeline import ParsingPipeline

DATA_DIR=Path(__file__).resolve().parents[2]/"parser_data"/"runs"
_LOG=logging.getLogger(__name__)


def now(): return datetime.now(timezone.utc).isoformat()


def data_dir():
    """Legacy receipt source for explicit migration only, never live status."""
    from .config import get_settings
    return Path(get_settings().runs_dir) if get_settings().runs_dir else DATA_DIR


def _validate_run_id(run_id):
    if not isinstance(run_id,str) or len(run_id)!=32 or any(c not in '0123456789abcdef' for c in run_id):
        raise FileNotFoundError


def _path(run_id):
    _validate_run_id(run_id)
    return data_dir()/(run_id+'.json')


def _service():
    from ..execution import service
    return service


def _sessions():
    from ..database import SessionLocal
    return SessionLocal


def _log_worker_error(run_id,stage,exc):
    _LOG.error('parsing run=%s stage=%s exception=%s',run_id,stage,type(exc).__name__)


def _database_unavailable(exc):
    _log_worker_error('-', 'execution_database', exc)
    return HTTPException(503,detail={
        'code':'EXECUTION_UNAVAILABLE',
        'message':'后台任务记录暂不可用，请稍后刷新；不要重复上传已受理材料。',
    })


def _material_path(pdf_url):
    from ..config import UPLOAD_DIR
    relative=Path(pdf_url or '')
    if not relative.parts or relative.parts[0]!='uploads':
        raise ParseError('INVALID_ORIGINAL_REFERENCE')
    original=UPLOAD_DIR.joinpath(*relative.parts[1:]).resolve()
    if not original.is_relative_to(UPLOAD_DIR.resolve()):
        raise ParseError('INVALID_ORIGINAL_REFERENCE')
    return original


def upload_manifest(uploads):
    """Persist portable server-owned references, not machine-specific paths."""
    from .cache import file_digest
    manifest=[]
    for item in uploads:
        original=_material_path(item.get('pdf_url'))
        if not original.is_file() or original!=Path(item['path']).resolve():
            raise ParseError('ORIGINAL_STORAGE_UNAVAILABLE')
        digest=file_digest(original)
        if item.get('source_sha256') and item['source_sha256']!=digest:
            raise ParseError('ORIGINAL_CHANGED')
        manifest.append({**{key:deepcopy(item[key]) for key in
            ('filename','pdf_url','type_code','classification','parsing_options') if key in item},'source_sha256':digest})
    if not manifest:
        raise ParseError('EMPTY_UPLOAD_BATCH')
    return manifest


def material_version(uploads):
    identity=[dict(filename=item.get('filename') or item.get('source_filename'),
                   source_sha256=item.get('source_sha256'),type_code=item.get('type_code'),
                   **({'parsing_options':item['parsing_options']} if item.get('parsing_options') else {})) for item in uploads]
    return hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()


def submit(uploads,owner_id,*,create_task=False,upload_id=None,task_input=None,review_config=None):
    """Return only after acceptance and queue insertion commit together."""
    manifest=upload_manifest(uploads)
    if review_config:
        for item in manifest:
            item['review_config'] = deepcopy(review_config)
    batch_ids={Path(item['pdf_url']).parts[1] for item in manifest}
    if upload_id is not None:
        _validate_run_id(upload_id)
    batch=upload_id or (next(iter(batch_ids)) if len(batch_ids)==1 else uuid.uuid4().hex)
    run_id=batch if len(batch)==32 and all(c in '0123456789abcdef' for c in batch) else uuid.uuid4().hex
    try:
        with _sessions()() as db:
            task=None
            if create_task:
                from ..models import User
                from ..business_review.task_creation import create_upload_task
                task=create_upload_task(db,run_id,db.get(User,owner_id),**(task_input or {}))
            request=_service().accept_execution(db,owner_id=owner_id,stage='parse',batch_id=batch,
                input_version=(hashlib.sha256((material_version(manifest)+json.dumps(review_config,sort_keys=True)).encode()).hexdigest()
                               if review_config else material_version(manifest)),execution_id=run_id,
                task_id=task.id if task is not None else None,
                payload={'uploads':manifest,'create_task':bool(create_task),
                         'filenames':[item['filename'] for item in manifest],
                         **({'review_config':deepcopy(review_config)} if review_config else {})})
            if bool(request.payload.get('create_task')) != bool(create_task):
                raise ValueError('UPLOAD_PURPOSE_CHANGED')
            accepted_id=request.id
            db.commit()
        return accepted_id
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from None


def read_run(run_id,owner_id,*,db=None):
    _validate_run_id(run_id)
    try:
        if db is None:
            with _sessions()() as session:
                return read_run(run_id,owner_id,db=session)
        run=_service().get_execution(db,run_id,owner_id)
        if run.get('execution',{}).get('stage')!='parse':
            raise FileNotFoundError
        return run
    except LookupError:
        raise FileNotFoundError from None
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from None


def recover_redecide_run(run_id,owner_id):
    run=read_run(run_id,owner_id)
    if run.get('state')!='completed' or not isinstance(run.get('result'),dict):
        raise ValueError('解析回执尚未完成')
    from .pipeline import refresh_parse_result
    return refresh_parse_result(run['result'])


def _execute(execution):
    """Registered parse handler; OCR/AI executes with no database Session held."""
    from .cache import file_digest
    payload=execution['payload']
    uploads=[]
    for item in payload.get('uploads') or []:
        original=_material_path(item.get('pdf_url'))
        if not original.is_file():
            raise ParseError('ORIGINAL_STORAGE_UNAVAILABLE')
        if file_digest(original)!=item.get('source_sha256'):
            raise ParseError('ORIGINAL_CHANGED')
        uploads.append({**deepcopy(item),'path':str(original)})
    if not uploads:
        raise ParseError('EMPTY_UPLOAD_BATCH')
    from ..execution.progress import report_progress
    total=len(uploads)
    completed=0
    filename=''
    last_completed=None
    labels={'document':'正在准备文件识别','document_done':'文件处理完成',
            'ocr':'正在识别文字','ocr_region':'正在识别局部文字',
            'mapping':'正在提取业务字段','vision':'正在核对原件内容',
            'vision_region':'正在核对原件局部内容','vision_correction':'正在核对原件局部内容',
            'structure':'正在整理表格和跨页内容','terms':'正在提取授信条款',
            'invoice_items':'正在提取货品明细','field_resolution':'正在核对并整理识别字段'}

    def progress(**event):
        nonlocal completed,filename,last_completed
        stage=event.get('stage') or 'document'
        filename=event.get('filename') or filename
        completed=event.get('completed_documents',completed)
        label=labels.get(stage,'正在解析材料')
        # Page callbacks identify work in progress, never pages completed.
        if event.get('page'):
            label+=f" · 正在处理第 {event['page']}"+(f"/{event['total_pages']}" if event.get('total_pages') else '')+' 页'
        if event.get('total_chunks') is not None:
            label+=f" · 已完成 {event.get('completed_chunks',0)}/{event['total_chunks']} 组"
        item={'id':str(completed if stage=='document_done' else completed+1),
              'label':label,'materials':[filename] if filename else []}
        if stage=='document_done':
            last_completed=item
        active=[] if stage in {'document_done','field_resolution'} else [item]
        if 'active_documents' in event:
            active=deepcopy(event['active_documents'])
            for current in active:
                current['label']=labels.get(current.get('label'),current.get('label') or label)
                if current.get('total_chunks') is not None:
                    current['label']+=f" · 已完成 {current.get('completed_chunks',0)}/{current['total_chunks']} 组"
                if current.get('active_pages'):
                    current['label']+=' · 正在处理第 '+ '、'.join(map(str,current['active_pages']))+' 页'
        if event.get('last_completed') is not None:
            last_completed=deepcopy(event['last_completed'])
        elif event.get('last_completed_group') is not None:
            last_completed=deepcopy(event['last_completed_group'])
        if last_completed:
            last_completed['label']=labels.get(last_completed.get('label'),last_completed.get('label') or label)
        # File parsing and AI field groups are sequential phases with separate
        # counters. A completed file is not an already completed field session.
        groups=event.get('total_groups')
        report_progress('field_resolution_groups' if groups is not None else stage,label,
            total=groups if groups is not None else total,
            completed=event.get('completed_groups',0) if groups is not None else completed,
            active=active,last_completed=last_completed)

    pipeline=ParsingPipeline(progress=progress,review_definition=(payload.get('review_config') or {}).get('definition'))
    try:
        result=pipeline.parse(uploads,run_id=execution['id'])
        if payload.get('review_config'):
            result['review_config']=deepcopy(payload['review_config'])
        result['parse_run_id']=execution['id']
        report_progress('parsing_save','正在保存识别结果',total=total,completed=completed,active=[],last_completed=last_completed)
        return result
    finally:
        try:
            pipeline.close()
        except Exception as exc:
            _log_worker_error(execution['id'],'pipeline_close',exc)


def register_handlers():
    from ..execution.registry import register_handler
    register_handler('parse',_execute)


def save_completed(result,owner_id):
    """Register real synchronous evidence through the durable import boundary."""
    run_id=uuid.uuid4().hex
    result=deepcopy(result)
    result['parse_run_id']=run_id
    try:
        with _sessions()() as db:
            _service().import_completed_execution(db,execution_id=run_id,owner_id=owner_id,
                stage='parse',batch_id=run_id,input_version=material_version(result.get('documents') or []),
                payload={'create_task':False,'filenames':[d.get('source_filename','') for d in result.get('documents') or []]},
                result=result)
            db.commit()
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from None
    _name_cache_origin(result,run_id)
    return result


def _name_cache_origin(result,run_id):
    try:
        from .cache import ResultCache,context_version
        from .config import get_settings
        from .registry import SCHEMA_VERSION
        from .rule_fields import RULE_FIELD_SCHEMA_VERSION
        cfg=get_settings()
        cache=ResultCache(cfg.result_cache_enabled,cfg.result_cache_dir or None)
        for document in result.get('documents',[]):
            for version in (SCHEMA_VERSION+':'+RULE_FIELD_SCHEMA_VERSION,SCHEMA_VERSION):
                cache.attribute([document.get('source_sha256')],cfg.ocr_provider,cfg.vision_model,
                    context_version(cfg,version,document.get('type_code')),run_id)
    except Exception:
        pass  # Cache provenance is auxiliary; execution/result persistence is not.


def verified_document(document,owner_id,*,db=None,receipt_cache=None):
    """Bind editable task input to an immutable, server-owned parsing receipt."""
    if not document.parse_run_id:
        # Legacy/manual entry stays possible, with explicit unverified quality.
        fields={k:v for k,v in document.fields.items() if not k.startswith("_")}
        fields["_parsing"]=dict(document_errors=["NO_SERVER_PARSING_RECEIPT"],fields={})
        return fields,document.field_sources
    # The caller may reuse an owner-authorized immutable receipt within this
    # request. Original identity and bytes are still checked for every document.
    cache_key=(owner_id,document.parse_run_id)
    run=receipt_cache.get(cache_key) if receipt_cache is not None else None
    if run is None:
        run=(read_run(document.parse_run_id,owner_id) if db is None
             else read_run(document.parse_run_id,owner_id,db=db))
        if receipt_cache is not None:receipt_cache[cache_key]=run
    if run["state"]!="completed": raise ValueError("解析尚未完成")
    matches=[d for d in run["result"]["documents"] if d["doc_code"]==document.doc_code]
    if len(matches)!=1: raise ValueError("识别凭据与单据不匹配")
    original=matches[0]
    if original["type_code"]!=document.type_code or original.get("pdf_file")!=document.pdf_file:
        raise ValueError("识别凭据与原件不匹配")
    if document.type_code=="UNKNOWN" or (not original["fields"] and not original.get("issues")):
        raise ValueError("文件尚未完成识别，请核实后重新解析")
    # Do not accept a replaced original under the same receipt.
    from ..config import UPLOAD_DIR
    relative=Path(document.pdf_file or "")
    if not relative.parts or relative.parts[0]!="uploads": raise ValueError("原件路径无效")
    source=UPLOAD_DIR.joinpath(*relative.parts[1:]).resolve()
    if not source.is_relative_to(UPLOAD_DIR.resolve()) or not source.is_file(): raise ValueError("原件不存在")
    if hashlib.sha256(source.read_bytes()).hexdigest()!=original.get("source_sha256"):
        raise ValueError("原件已变化，必须重新解析")
    fields={};sources={};audit={};unresolved=[];pending=[]
    for f in original["fields"]:
        key=f["key"]
        supplied=document.fields.get(key)
        reason=document.field_confirmations.get(key,"").strip()
        evidence=(getattr(document,'field_evidence',None) or {}).get(key) or {}
        changed=supplied!=f["value"]
        if changed or reason or evidence:
            from .normalization import normalize, normalize_choice
            try:
                supplied=normalize(supplied,f["data_type"])
                if f['data_type']=='rows':
                    from .records import ROW_MODELS,normalize_records
                    if key in ROW_MODELS:supplied=normalize_records(supplied,key)
                if f.get('choices'):
                    supplied=normalize_choice(supplied,{'choices':{v:[] for v in f['choices']}})
            except (ValueError,TypeError): raise ValueError(f"字段 {f['label']} 格式不正确") from None
        else:
            supplied=f["value"]
        changed=supplied!=f["value"]
        # Client coordinates or an explanation alone are not new source evidence.
        # Select only a clean, active value/source pair already present in this
        # server-owned receipt. Keep arbitrary corrections visible but unverified.
        selected_source=None
        if evidence and evidence.get('source_sha256')==original['source_sha256']:
            import math
            choices=list(f.get('candidates') or [])
            if f.get('status') in {'accepted','confirmed'} and not f.get('issues'):
                choices.append(dict(normalized_value=f['value'],source=f.get('source'),issues=[]))
            for candidate in choices:
                if (not isinstance(candidate,dict) or candidate.get('superseded') or candidate.get('issues')
                        or candidate.get('normalized_value')!=supplied):
                    continue
                candidate_source=candidate.get('source')
                if not isinstance(candidate_source,dict) or candidate_source!=evidence.get('source'):
                    continue
                page=candidate_source.get('page');box=candidate_source.get('bbox')
                if type(page) is not int or page<1 or not isinstance(box,(list,tuple)) or len(box)!=4:
                    continue
                if not all(type(v) in (int,float) and math.isfinite(v) for v in box):
                    continue
                if not (0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1):
                    continue
                selected_source=deepcopy(candidate_source)
                break
        # Unchanged, previously accepted machine facts may keep their existing
        # source. A plain note must not promote an unresolved machine field.
        confirmed=(supplied not in (None,'') and (selected_source is not None or
            (not changed and bool(reason) and f['status'] in {'accepted','confirmed'} and bool(f.get('source')))))
        status='confirmed' if confirmed else 'needs_review' if changed else f['status']
        fields[key]=supplied
        if selected_source is not None:sources[key]=selected_source
        elif not changed and f.get("source"):sources[key]=f["source"]
        if f["required"] and status not in {"accepted","confirmed"}: unresolved.append(key)
        if status in {"needs_review","conflict"}: pending.append(key)
        audit[key]=dict(machine=f,final_value=supplied,status=status,confirmation_reason=reason if confirmed else None,
            confirmed_by=owner_id if confirmed else None,confirmed_at=now() if confirmed else None,
            correction_reason=reason if changed else None,source=sources.get(key),
            evidence_selection=evidence if selected_source is not None else None)
    fields["_parsing"]=dict(run_id=run["id"],source_sha256=original["source_sha256"],schema_version=original["schema_version"],
        fields=audit,unresolved_required=unresolved,unresolved_fields=pending,document_errors=original.get("issues",[]))
    if original.get('review_definition'):
        fields['_parsing']['review_definition']=deepcopy(original['review_definition'])
    from .original_text_context import original_text_context
    fields['_parsing']['source_context'] = original_text_context(
        original['source_sha256'], original.get('ocr_text_pages') or [], original.get('page_count'))
    if isinstance(original.get('visual_observations'),list):
        fields['_parsing']['visual_observations']=deepcopy(original['visual_observations'])
    if original.get('classification'):
        fields['_parsing']['classification']=deepcopy(original['classification'])
    from .rule_fields import project_rule_fields
    fields['_rule_fields'] = project_rule_fields(document.type_code, fields)
    return fields,sources
