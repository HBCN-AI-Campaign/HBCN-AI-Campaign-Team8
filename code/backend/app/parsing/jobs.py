"""Bounded single-process jobs. Disk receipts survive; interrupted jobs need retry."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import uuid

from .pipeline import ParsingPipeline
from .contracts import ParseError

DATA_DIR=Path(__file__).resolve().parents[2]/"parser_data"/"runs"
_WORKER=ThreadPoolExecutor(max_workers=1,thread_name_prefix="document-parser")
_CAPACITY=threading.BoundedSemaphore(2)
_LOCK=threading.RLock()
_PROCESS=uuid.uuid4().hex


def now(): return datetime.now(timezone.utc).isoformat()


def data_dir():
    """Receipt directory: `PARSER_RUNS_DIR` when set, else parser_data/runs beside the code."""
    from .config import get_settings
    configured=get_settings().runs_dir
    return Path(configured) if configured else DATA_DIR


def _path(run_id):
    if len(run_id)!=32 or any(c not in "0123456789abcdef" for c in run_id): raise FileNotFoundError
    return data_dir()/(run_id+".json")


def _write(run):
    dest_dir=data_dir()
    dest_dir.mkdir(parents=True,exist_ok=True)
    dest=_path(run["id"])
    temp=dest.with_suffix(".tmp")
    with _LOCK:
        temp.write_text(json.dumps(run,ensure_ascii=False,allow_nan=False),encoding="utf-8")
        temp.replace(dest)


def read_run(run_id,owner_id):
    with _LOCK:
        run=json.loads(_path(run_id).read_text(encoding="utf-8"))
        if run["owner_id"]!=owner_id: raise FileNotFoundError
        if run["state"] in {"queued","running"} and run["process"]!=_PROCESS:
            run.update(state="interrupted",error="解析进程已重启，请重新提交材料",
                       detail="解析服务已重启，本批材料尚未解析完成；原件和处理记录已保留。",updated_at=now())
            _write(run)
        if run.get('task_state') in {'queued', 'running'} and run.get('task_process') != _PROCESS:
            run.update(task_state='interrupted',
                       task_error='保存服务已重启；解析结果已保留，可继续保存，无需重新上传。',updated_at=now())
            _write(run)
        return run


def recover_redecide_run(run_id, owner_id):
    """Return an offline refreshed result for an existing completed run.

    This never writes the original receipt and never invokes OCR/model providers.
    Business-review integration may match returned documents by ``doc_code`` and
    apply the fields as a separate current-decision layer.
    """
    run=read_run(run_id,owner_id)
    if run.get("state")!="completed" or not isinstance(run.get("result"),dict):
        raise ValueError("解析回执尚未完成")
    from .pipeline import refresh_parse_result
    return refresh_parse_result(run["result"])


def submit(uploads,owner_id,*,create_task=False):
    if not _CAPACITY.acquire(blocking=False): return None
    run=dict(id=uuid.uuid4().hex,owner_id=owner_id,process=_PROCESS,state="queued",created_at=now(),updated_at=now(),result=None)
    run.update(create_task=create_task, filenames=[item['filename'] for item in uploads])
    try:
        _write(run)
        _WORKER.submit(_execute,run,uploads)
    except Exception:
        _CAPACITY.release()
        raise
    return run["id"]


def save_completed(result,owner_id):
    """Give synchronous compatibility callers the same immutable receipt."""
    run_id=uuid.uuid4().hex
    result["parse_run_id"]=run_id
    _write(dict(id=run_id,owner_id=owner_id,process=_PROCESS,state="completed",
                created_at=now(),updated_at=now(),result=result))
    _name_cache_origin(result,run_id)
    return result


def _name_cache_origin(result,run_id):
    """Reused results must name the receipt they came from, even on this path."""
    try:
        from .cache import ResultCache, context_version
        from .config import get_settings
        from .registry import SCHEMA_VERSION
        from .rule_fields import RULE_FIELD_SCHEMA_VERSION
        cfg=get_settings()
        cache=ResultCache(cfg.result_cache_enabled,cfg.result_cache_dir or None)
        for document in result.get("documents",[]):
            digest = [document.get("source_sha256")]
            # New writes use the rule-field-aware context. Also name a legacy
            # entry created by the synchronous compatibility path so an older
            # cached OCR receipt keeps its provenance after an upgrade.
            for version in (SCHEMA_VERSION+":"+RULE_FIELD_SCHEMA_VERSION, SCHEMA_VERSION):
                cache.attribute(digest, cfg.ocr_provider, cfg.vision_model,
                    context_version(cfg, version, document.get("type_code")), run_id)
    except Exception:
        pass


def _failure_detail(exc):
    """把异常翻译成业务能看懂的一句话，而不是只留 PARSING_FAILED。

    解析失败最常见的原因是外部服务（OCR / 大模型）不可用，用户看不到原因时
    只能反复重试。这里保留原始错误码，同时给出可执行的提示。
    """
    code = str(exc).strip() or exc.__class__.__name__
    hints = (
        ("OCR_", "OCR 服务未返回文字"),
        ("TEXTIN_", "TextIn 服务不可用"),
        ("SEMANTIC_TIMEOUT", "大模型识别超时"),
        ("SEMANTIC_HTTP_", "大模型接口返回错误"),
        ("SEMANTIC_", "大模型返回内容不合规"),
        ("VISION_IMAGE_NOT_AUTHORIZED", "图像核对未获授权"),
        ("PDF_", "文件无法读取"),
    )
    for prefix, hint in hints:
        if code.startswith(prefix):
            return f"{hint}（{code[:120]}）" if code != prefix else hint
    return code[:200]


def _execute(run,uploads):
    def progress(**event):
        run.update(state="running",progress=event,updated_at=now())
        _write(run)
    pipeline=None
    try:
        progress(stage="preparing")
        pipeline=ParsingPipeline(progress=progress)
        result=pipeline.parse(uploads,run_id=run["id"])
        result["parse_run_id"]=run["id"]
        run.update(state="completed", result=result, error=None, error_detail=None, detail=None, updated_at=now())
        _write(run)  # verified_document reads this receipt during task creation.
    except Exception as exc:
        # error_detail 是排障用的稳定分类（dev 引入）；detail 是给业务看的中文提示（xy 引入）。
        # 两者都写：前端优先显示 detail，排障时仍能按 error_detail 归类。
        detail = type(exc).__name__
        if isinstance(exc, ModuleNotFoundError) and getattr(exc, "name", None):
            detail = f"missing_dependency:{exc.name}"
        elif isinstance(exc, ParseError):
            detail = str(exc)[:120] or type(exc).__name__
        run.update(state="failed", error="PARSING_FAILED", error_detail=detail,
                   detail=_failure_detail(exc), updated_at=now())
    else:
        if run.get('create_task'):
            try:
                from .task_submission import finish_task
                finish_task(run)
            except Exception:
                run.update(task_state='failed', task_error='任务保存未完成；解析结果已保留，可继续保存，无需重新上传。',
                           updated_at=now())
                _write(run)
    finally:
        try:
            if pipeline:
                pipeline.close()
        except Exception:
            pass  # Closing a provider must not erase a completed parsing receipt.
        finally:
            try:
                # Successful parsing was already persisted before task continuation.
                # Do not overwrite a concurrent resume request with this older dict.
                if run.get('state') != 'completed':
                    _write(run)
            finally:
                _CAPACITY.release()


def verified_document(document,owner_id):
    """Bind editable task input to an immutable, server-owned parsing receipt."""
    if not document.parse_run_id:
        # Legacy/manual entry stays possible, with explicit unverified quality.
        fields={k:v for k,v in document.fields.items() if not k.startswith("_")}
        fields["_parsing"]=dict(document_errors=["NO_SERVER_PARSING_RECEIPT"],fields={})
        return fields,document.field_sources
    run=read_run(document.parse_run_id,owner_id)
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
                from copy import deepcopy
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
    if original.get('classification'):
        from copy import deepcopy
        fields['_parsing']['classification']=deepcopy(original['classification'])
    from .rule_fields import project_rule_fields
    fields['_rule_fields'] = project_rule_fields(document.type_code, fields)
    return fields,sources
