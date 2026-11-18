from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from .answer_graph import build_answer_graph
from .config import settings
from .engine import engine_kind, get_engine
from .postgres_engine import SUPPORTED_EXTENSIONS
from .runtime_client import SDKRuntime
from .schemas import AnswerResponse, RequestValidationResponse, RetrievalResponse
from .evidence_context import utf16_units
from .legal_applicability import LegalContext
from .graph_transport import GraphRun
from .document_store import DocumentConflict
from .document_quality import QualityReview
from .reference_security import ReferenceForbidden, resolve_principal
from .web_context import WebSnapshot, WebContextSource
from .personal_namespace import current_namespace, NAMESPACE_CONTRACT


router = APIRouter(prefix="/api/v1")
answer_slots = threading.BoundedSemaphore(4)


@router.get("/namespace")
def personal_namespace_contract():
    # No DB initialization or model/provider calls. Must be checked before upload.
    if not current_namespace.get() or not settings.RAG_PERSONAL_NAMESPACES_ENABLED:
        raise HTTPException(503, "此实例未开启个人知识库隔离")
    return {"contract": NAMESPACE_CONTRACT, "isolation": "personal_schema",
            "document_retry": True, "document_retrieval_toggle": True}


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def runtime_character_limit(cls, value):
        if utf16_units(value) > 4000:
            raise ValueError("会话内容超过 SDK 的 4000 UTF-16 字符限制")
        return value


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    scope: Literal["all", "business_rules", "project_design", "law"] = "all"
    top_k: int = Field(default=5, ge=1, le=8)
    conversation: list[ConversationMessage] = Field(default_factory=list, max_length=12)
    sources: list[Literal["knowledge_base", "pkulaw", "web_context"]] = Field(default_factory=lambda: ["knowledge_base"], min_length=1, max_length=3)
    web_context: list[WebSnapshot] = Field(default_factory=list, max_length=4)
    purpose: Literal["reference", "case_assessment"] = "reference"
    legal_context: LegalContext | None = None
    document_ids: list[str] | None = Field(default=None, min_length=1, max_length=20)

    @field_validator("document_ids")
    @classmethod
    def valid_document_ids(cls, value):
        if value is None:
            return value
        normalized = [str(uuid.UUID(item)) for item in value]
        if len(normalized) != len(set(normalized)):
            raise ValueError("资料编号不能重复")
        return normalized

    @model_validator(mode="after")
    def source_scope(self):
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("来源不能重复")
        if "pkulaw" in self.sources and self.scope not in {"all", "law"}:
            raise ValueError("北大法宝仅用于 law/all 范围，不能扩展当前知识范围")
        if bool(self.web_context) != ("web_context" in self.sources):
            raise ValueError("网页上下文须显式选择来源并提交实际文本快照")
        if sum(len(item.text.encode()) for item in self.web_context) > 160000:
            raise ValueError("网页上下文超过 160000 UTF-8 字节预算，不能静默截断")
        if len({(item.url, item.captured_at, item.text) for item in self.web_context}) != len(self.web_context):
            raise ValueError("网页快照不能重复提交")
        return self

    @field_validator("query")
    @classmethod
    def nonempty_query(cls, value):
        if not value.strip():
            raise ValueError("问题不能为空")
        return value.strip()


def postgres_engine():
    if engine_kind() != "postgres":
        raise HTTPException(503, "此接口需要 PostgreSQL 引擎，请检查服务配置")
    return get_engine()


def valid_uuid(value):
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(404, "文档或片段不存在") from None


@router.get("/ready")
def ready(request: Request):
    startup_error = getattr(request.app.state, "startup_error", None)
    if startup_error:
        return JSONResponse(status_code=503, content={
            "status": "unavailable", "message": startup_error,
        })
    try:
        if engine_kind() == "local":
            engine = get_engine()
            if not engine.embedding.configured:
                raise RuntimeError("local embedding is unconfigured")
            resources = engine.store.readiness()
            return {"status": "ready", "engine": "local", **resources,
                    "embedding": "configured_not_probed",
                    "note": "已检查本地存储及配置；未调用模型、Embedding或OCR，不代表真实业务验收通过"}
        resources = postgres_engine().readiness()
        runtime_ready = SDKRuntime().health()
        fully_ready = runtime_ready and resources.get("unverified_ready_documents", 0) == 0
        return JSONResponse(status_code=200 if fully_ready else 503, content={
            "status": "ready" if fully_ready else "degraded", "engine": engine_kind(),
            **resources, "sdk_runtime": "ready" if runtime_ready else "unavailable",
            "note": "就绪检查不产生模型费用；模型调用由上传与问答真实验收验证",
        })
    except Exception:
        return JSONResponse(status_code=503, content={"status": "unavailable", "message": "数据库或向量检索尚未就绪，请检查资源配置"})


@router.post("/ingestions", status_code=202)
async def ingest(
    file: UploadFile = File(...), scope: Literal["business_rules", "project_design", "law"] = Form("business_rules"),
    source_url: str = Form(""), jurisdiction: str = Form("", max_length=100),
):
    filename = file.filename or ""
    if Path(filename).name.startswith(".") or Path(filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise HTTPException(415, "当前支持 PDF、DOCX、XLSX、文本、HTML 或常见图片，请转换旧版 Office 文件")
    provenance = {}
    if source_url:
        try:
            parsed_url = HttpUrl(source_url)
            if parsed_url.username or parsed_url.password:
                raise ValueError("来源地址不能含凭证")
            provenance["original_url"] = str(parsed_url)
        except ValueError:
            raise HTTPException(422, "来源地址必须是有效的 HTTP/HTTPS 地址") from None
    if jurisdiction:
        provenance["jurisdiction"] = jurisdiction
    if scope == "law":
        provenance["validity_review"] = "未核验当前效力和完整附件，需业务/法律人员复核适用范围"
    try:
        content = await file.read(settings.MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    if not content:
        raise HTTPException(422, "文件为空")
    if len(content) > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "文件超过上传大小限制")
    if engine_kind() == "local":
        # Keep the v1 ingestion contract usable for the local acceptance engine.
        engine = await run_in_threadpool(get_engine)
        document_ids = await run_in_threadpool(
            engine.upload, scope=scope, filename=filename, content=content,
            content_type=file.content_type or "application/octet-stream",
        )
        document = await run_in_threadpool(engine.store.get_document, document_ids[0])
        created = True
    else:
        engine = await run_in_threadpool(postgres_engine)
        document, created = await run_in_threadpool(
            engine.submit, scope=scope, filename=filename, content=content,
            content_type=file.content_type or "application/octet-stream", provenance=provenance,
        )
    return {"document": document, "created": created, "status_url": f"/api/v1/documents/{document['id']}"}


@router.get("/documents/{document_id}")
def document_status(document_id: str):
    if engine_kind() == "local":
        row = get_engine().store.get_document(document_id)
        if not row:
            raise HTTPException(404, "文档不存在")
        return row
    engine = postgres_engine()
    row = engine.documents.get(valid_uuid(document_id))
    if not row:
        raise HTTPException(404, "文档不存在")
    return engine.documents.public(row)


@router.post("/documents/{document_id}/retry", status_code=202)
def retry_document(document_id: str):
    if engine_kind() == "local":
        raise HTTPException(409, "本地引擎同步完成入库，不支持异步重试；请核对失败原因后重新上传")
    try:
        return {"document": postgres_engine().retry(valid_uuid(document_id))}
    except LookupError:
        raise HTTPException(404, "文档不存在") from None
    except DocumentConflict:
        raise HTTPException(409, "只能重试处理失败的文档") from None


class DocumentRetrievalToggle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.put("/documents/{document_id}/retrieval")
def toggle_document_retrieval(document_id: str, payload: DocumentRetrievalToggle):
    if not current_namespace.get():
        raise HTTPException(403, "此入口仅供个人知识库使用")
    engine = postgres_engine()
    try:
        row = engine.documents.set_retrieval(valid_uuid(document_id), engine.chunks,
            **payload.model_dump(), actor=current_namespace.get())
    except LookupError:
        raise HTTPException(404, "文档不存在") from None
    except DocumentConflict:
        raise HTTPException(409, "文档尚未完成处理或内容版本已变化") from None
    return {"document": engine.documents.public(row)}


class DocumentWithdrawal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: Literal["superseded", "incorrect", "authorization_revoked", "quality_issue", "other"]


def local_ui_reviewer(request: Request):
    from .main import require_local_ui_session
    require_local_ui_session(request)
    if not settings.RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE:
        raise HTTPException(404, "文档质量复核接口未开放")
    return resolve_principal(settings.RAG_UI_DOCUMENT_REVIEW_KEY.get_secret_value(),
                             settings.RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE)


def document_reviewer(request: Request, x_document_review_key: str | None = Header(default=None)):
    if not settings.RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE:
        raise HTTPException(404, "文档质量复核接口未开放")
    if x_document_review_key is None and settings.RAG_UI_DOCUMENT_REVIEW_KEY.get_secret_value():
        return local_ui_reviewer(request)
    return resolve_principal(x_document_review_key, settings.RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE)


@router.get("/documents/{document_id}/quality")
def document_quality(document_id: str, actor=Depends(document_reviewer)):
    engine = postgres_engine()
    row = engine.documents.get(valid_uuid(document_id))
    if not row or row["state"] == "withdrawn":
        raise HTTPException(404, "文档不存在或不可用")
    try:
        actor.require(row["scope"], "reviewer")
    except ReferenceForbidden:
        raise HTTPException(403, "无权复核此知识范围") from None
    return {"document": engine.documents.public(row), "pages": row["pages"],
            "notice": "解析结果尚需与原件逐单元核对，质量复核不构成法规或业务审批"}


@router.post("/documents/{document_id}/quality-review", status_code=202)
def review_document_quality(document_id: str, payload: QualityReview, actor=Depends(document_reviewer)):
    try:
        document = postgres_engine().review_quality(valid_uuid(document_id), payload, actor)
    except LookupError:
        raise HTTPException(404, "文档不存在") from None
    except ReferenceForbidden:
        raise HTTPException(403, "无权复核此知识范围") from None
    except DocumentConflict:
        raise HTTPException(409, "状态、内容或复核范围不匹配，请重新核对") from None
    return {"document": document}


class QualityRecheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post("/documents/{document_id}/quality-recheck", status_code=202)
def recheck_document_quality(document_id: str, payload: QualityRecheck, actor=Depends(document_reviewer)):
    try:
        document = postgres_engine().recheck_quality(valid_uuid(document_id), payload.expected_sha256, actor)
    except LookupError:
        raise HTTPException(404, "文档不存在") from None
    except ReferenceForbidden:
        raise HTTPException(403, "无权重检此知识范围") from None
    except DocumentConflict:
        raise HTTPException(409, "文档版本或重检状态不匹配") from None
    return {"document": document}


@router.post("/documents/{document_id}/withdraw")
def withdraw_document(document_id: str, payload: DocumentWithdrawal):
    try:
        document = postgres_engine().withdraw(valid_uuid(document_id), **payload.model_dump())
    except LookupError:
        raise HTTPException(404, "文档不存在") from None
    except DocumentConflict:
        raise HTTPException(409, "文档版本不匹配，请重新核对") from None
    return JSONResponse(content=jsonable_encoder({"document": document}),
                        headers={"Cache-Control": "no-store"})


@router.post("/documents/{document_id}/restore")
def restore_document(document_id: str, payload: QualityRecheck):
    try:
        document = postgres_engine().restore(valid_uuid(document_id), expected_sha256=payload.expected_sha256)
    except LookupError:
        raise HTTPException(404, '文档不存在') from None
    except DocumentConflict as exc:
        raise HTTPException(409, str(exc)) from None
    return {'document': document}


@router.get("/documents/{document_id}/content")
def document_content(document_id: str, chunk_id: str | None = Query(default=None), include_withdrawn: bool = False):
    try:
        if engine_kind() == "local":
            result = get_engine().store.content(document_id, chunk_id)
        else:
            result = postgres_engine().content(valid_uuid(document_id), valid_uuid(chunk_id) if chunk_id else None,
                                               include_withdrawn=include_withdrawn)
    except LookupError:
        raise HTTPException(404, "片段不属于该文档或不存在") from None
    if result is None:
        raise HTTPException(404, "文档不存在")
    return result


@router.get("/documents/{document_id}/source")
def document_source(document_id: str, include_withdrawn: bool = False):
    if engine_kind() == "local":
        raise HTTPException(404, "本地引擎未保存原件，仅支持查看已入库解析片段")
    engine = postgres_engine()
    row = engine.documents.get(valid_uuid(document_id))
    if not row or (row["state"] == "withdrawn" and not include_withdrawn) or not engine.documents.original_path(document_id).is_file():
        raise HTTPException(404, "原件不存在")
    is_pdf = Path(row["name"]).suffix.lower() == ".pdf"
    return FileResponse(
        engine.documents.original_path(document_id), filename=row["name"],
        media_type="application/pdf" if is_pdf else "application/octet-stream",
        content_disposition_type="inline" if is_pdf else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"},
    )


def answer_state(payload):
    return {**payload.model_dump(exclude={"web_context"}), "attempts": 0, "warnings": []}


@router.post("/answers", response_model=AnswerResponse, responses={
    422: {"model": RequestValidationResponse, "description": "请求格式错误；只返回字段位置和错误类别"},
})
async def answer(payload: AnswerRequest, request: Request, web_key: str | None = Header(default=None, alias="X-Web-Context-Key")):
    return await graph_response(payload, request, generate_answer=True, web_key=web_key)


@router.post("/retrievals", response_model=RetrievalResponse, responses={
    422: {"model": RequestValidationResponse, "description": "请求格式错误；只返回字段位置和错误类别"},
})
async def enhanced_retrieval(payload: AnswerRequest, request: Request, web_key: str | None = Header(default=None, alias="X-Web-Context-Key")):
    """Return original evidence after query planning; never generate an answer."""
    if payload.document_ids:
        from .main import _retrieve_evidence
        try:
            chunks = await run_in_threadpool(
                _retrieve_evidence, payload.query, payload.scope, payload.top_k,
                document_ids=payload.document_ids,
            )
        except Exception:
            raise HTTPException(502, "指定公共资料检索失败，请稍后重试") from None
        sources = []
        for index, chunk in enumerate(chunks, start=1):
            metadata = dict(chunk.get("metadata") or {})
            document_id = str(chunk.get("document_id") or "")
            if not document_id or document_id not in payload.document_ids:
                continue
            sources.append({"citation": index, "content": str(chunk.get("content") or ""),
                "document_id": document_id, "document_name": str(chunk.get("document_keyword") or document_id),
                "content_sha256": chunk.get("content_sha256"), "chunk_id": chunk.get("chunk_id"),
                "page": chunk.get("page_num"), "score": chunk.get("similarity"),
                "source_url": chunk.get("source_url"), "reader_url": chunk.get("reader_url"),
                "metadata": {**metadata, "scope": payload.scope}})
        return {"query": payload.query, "scope": payload.scope, "sources": sources,
                "warnings": [] if sources else ["指定资料中没有检索到可用片段"],
                "retrieval_rounds": 1, "evidence_status": "insufficient",
                "stop_reason": "document_filter_retrieval" if sources else "no_evidence"}
    if engine_kind() == "local":
        from .main import _retrieve_evidence
        try:
            chunks = await run_in_threadpool(_retrieve_evidence, payload.query, payload.scope, payload.top_k)
        except Exception:
            raise HTTPException(502, "检索依赖调用失败，请稍后重试") from None
        sources = []
        for index, chunk in enumerate(chunks, start=1):
            metadata = dict(chunk.get("metadata") or {})
            document_id = str(chunk.get("document_id") or "")
            document_name = str(chunk.get("document_keyword") or metadata.get("source") or "未命名文档")
            if not document_id:
                continue
            sources.append({"citation": index, "content": str(chunk.get("content") or ""),
                            "document_id": document_id, "document_name": document_name,
                            "chunk_id": chunk.get("chunk_id"),
                            "page": chunk.get("page_num"), "score": chunk.get("similarity"),
                            "metadata": {**metadata, "scope": payload.scope}})
        warnings = (["已返回候选片段，但本地检索未评估问题覆盖完整性；请核对来源，不据此自动通过审核"]
                    if sources else ["没有检索到证据；不应据此生成确定性审核结论"])
        if any(item["metadata"].get("quality_status") == "quality_review" for item in sources):
            warnings.append("候选片段含未经原件核对的OCR结果，请与原件核实后使用")
        return {"query": payload.query, "scope": payload.scope, "sources": sources,
                "warnings": warnings,
                "retrieval_rounds": 1,
                "evidence_status": "insufficient",
                "stop_reason": "coverage_not_assessed" if sources else "no_evidence",
                "source_status": {"knowledge_base": "ready" if sources else "empty"},
                "context_coverage": {"input_complete": False, "assessment": "not_run"}}
    return await graph_response(payload, request, generate_answer=False, web_key=web_key)


async def start_graph(payload, *, generate_answer=True, stream=False, web_key=None):
    web_source = (WebContextSource(payload.web_context, scope=payload.scope, key=web_key)
                  if payload.web_context else None)
    engine = await run_in_threadpool(postgres_engine)
    graph = build_answer_graph(engine, generate_answer=generate_answer, web_source=web_source)
    if not answer_slots.acquire(blocking=False):
        raise HTTPException(429, "当前检索请求较多，请稍后重试")
    return GraphRun(graph, answer_state(payload), answer_slots, stream=stream)


async def graph_response(payload, request, *, generate_answer, web_key=None):
    run = await start_graph(payload, generate_answer=generate_answer, web_key=web_key)
    try:
        while True:
            if await request.is_disconnected():
                raise HTTPException(499, "请求已断开")
            event = await run.next()
            if event is None:
                raise HTTPException(503, "本轮请求未返回完整结果")
            kind, data = event
            if kind == "result":
                return data
            if kind == "error":
                raise HTTPException(503, data["message"])
    finally:
        run.cancel()


class GraphStreamingResponse(StreamingResponse):
    """Cancel even if ASGI fails before entering the event generator."""

    def __init__(self, content, run):
        self.run = run
        super().__init__(content, media_type="text/event-stream",
                         headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.run.cancel()


@router.post("/answers/stream", responses={
    422: {"model": RequestValidationResponse, "description": "请求格式错误；只返回字段位置和错误类别"},
})
async def answer_stream(payload: AnswerRequest, web_key: str | None = Header(default=None, alias="X-Web-Context-Key")):
    run = await start_graph(payload, stream=True, web_key=web_key)

    async def events():
        try:
            while True:
                event = await run.next()
                if event is None:
                    break
                kind, data = event
                if kind != "pending":
                    yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        finally:
            run.cancel()

    return GraphStreamingResponse(events(), run)
