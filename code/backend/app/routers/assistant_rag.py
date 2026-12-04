"""Authenticated assistant proxy for the independent RAG service.

The browser only talks to the business backend; the RAG service token never
leaves this process.  This router deliberately mirrors the RAG v1 contract so
the UI can show real ingestion state and evidence without creating a second
knowledge-base implementation.
"""
from __future__ import annotations

import asyncio
import hashlib
import httpx
import logging
import re
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Role, User
from ..security import get_current_user, require_role
from ..database import get_db
from ..assistant_rag_scope import personal_config, verify_handshake, verify_namespace
from ..assistant_rag_catalog import shared_catalog
from ..assistant_rag_submissions import (
    PublicRagSubmission, event_record, list_owned, list_published, serialize,
)

assistant_user = Depends(require_role(Role.REVIEWER, Role.OPERATOR))

router = APIRouter(
    prefix="/api/assistant/v1/rag",
    tags=["assistant-rag"],
    dependencies=[assistant_user],
)

RagScope = Literal["business_rules", "project_design", "law"]
_RAG_SCOPES = set(RagScope.__args__)
logger = logging.getLogger(__name__)
PUBLIC_INGEST_POLL_SECONDS = 300
PUBLIC_INGEST_POLL_INTERVAL = 2


def _config() -> tuple[str, dict[str, str]]:
    base = settings.RAG_BASE_URL.rstrip("/")
    if not base or not settings.RAG_SERVICE_TOKEN:
        raise HTTPException(503, "知识库服务未配置")
    return base, {"Authorization": f"Bearer {settings.RAG_SERVICE_TOKEN}", "Accept": "application/json"}


def _require_shared_write():
    if settings.RAG_SHARED_READ_ONLY:
        raise HTTPException(403, "本地验证的公共知识库连接为只读，可检索和查看原文")


async def _request(method: str, path: str, *, user_id: int | None = None, **kwargs):
    if user_id is None and method.upper() != "GET" and not (
            method.upper() == "POST" and path in {"/api/v1/query", "/api/v1/retrievals"}):
        _require_shared_write()
    try:
        base, headers = _config() if user_id is None else personal_config(user_id)
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from None
    supplied = kwargs.pop("headers", {})
    try:
        timeout = (settings.ASSISTANT_RAG_REQUEST_TIMEOUT
                   if path == "/api/v1/retrievals" else settings.RAG_REQUEST_TIMEOUT)
        async with httpx.AsyncClient(timeout=timeout) as client:
            if user_id is not None:
                verify_handshake(await client.get(base + "/api/v1/namespace", headers=headers), headers)
            response = await client.request(method, f"{base}{path}", headers={**headers, **supplied}, **kwargs)
            if user_id is not None:
                verify_namespace(response, headers)
    except httpx.TimeoutException as exc:
        logger.warning("rag_proxy_timeout personal=%s error_type=%s", user_id is not None, type(exc).__name__)
        raise HTTPException(504, "知识库检索响应超时，本次未取得结果；不表示知识库没有相关资料") from None
    except httpx.RequestError as exc:
        logger.warning("rag_proxy_connection_failed personal=%s error_type=%s", user_id is not None, type(exc).__name__)
        raise HTTPException(503, "知识库服务暂时不可达") from None
    except (ValueError, httpx.HTTPStatusError):
        raise HTTPException(503, "个人知识库隔离尚未就绪；未转入公共知识库") from None
    if response.status_code >= 400:
        detail = response.json().get("detail", "知识库请求失败") if response.headers.get("content-type", "").startswith("application/json") else "知识库请求失败"
        raise HTTPException(response.status_code, detail)
    return response


def _id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        raise HTTPException(404, "文档或片段不存在") from None


def _receipt(payload):
    document = payload["document"]
    return {**payload, "status_url": f"/api/assistant/v1/rag/documents/{_id(document['id'])}"}


def _source_links(payload, *, shared=False):
    for item in payload.get("sources", []):
        doc = _id(item["document_id"])
        root = f"/api/assistant/v1/rag/{'library/' if shared else ''}documents/{doc}"
        item["source_url"] = root + "/source"
        item["reader_url"] = root + "/content" + (
            f"?chunk_id={_id(item['chunk_id'])}" if item.get("chunk_id") else "")
    return payload


@router.get("/library/documents/{document_id}/content")
async def library_content(document_id: str, chunk_id: str | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Shared rules remain a separate read-only source for task-bound chats.
    path = f"/api/v1/documents/{_id(document_id)}/content"
    if chunk_id:
        path += f"?chunk_id={_id(chunk_id)}"
    visible = await _visible_shared_document(document_id, db, historical=True)
    path += ('&' if '?' in path else '?') + 'include_withdrawn=true'
    payload = (await _request("GET", path)).json()
    if _rag_doc(payload).get('sha256') != visible['content_sha256']:
        raise HTTPException(409, '资料版本已变化，请刷新目录')
    return payload


@router.get("/library/documents/{document_id}/source")
async def library_source(document_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    visible = await _visible_shared_document(document_id, db, historical=True)
    response = await _request("GET", f"/api/v1/documents/{_id(document_id)}/source?include_withdrawn=true")
    if hashlib.sha256(response.content).hexdigest() != visible['content_sha256']:
        raise HTTPException(409, '资料版本已变化，请刷新目录')
    return Response(content=response.content, media_type=response.headers.get("content-type", "application/octet-stream"),
        headers={"Content-Disposition": response.headers.get("content-disposition", "attachment"),
                 "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


@router.get("/documents", dependencies=[assistant_user])
async def documents(user: User = Depends(get_current_user)):
    response = await _request("GET", "/api/v1/documents", user_id=user.id)
    payload = response.json()
    return {**payload, "documents": [doc for doc in payload.get("documents", [])
                                     if doc.get("state") != "withdrawn"]}


class DocumentDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.delete("/documents/{document_id}")
async def delete_personal_document(document_id: str, payload: DocumentDelete,
                                   user: User = Depends(get_current_user)):
    # Namespace authentication confines this operation to the current owner.
    return (await _request("POST", f"/api/v1/documents/{_id(document_id)}/withdraw",
        user_id=user.id, json={**payload.model_dump(), "reason": "authorization_revoked"})).json()


@router.delete("/library/documents/{document_id}",
               dependencies=[Depends(require_role(Role.REVIEWER))])
async def delete_shared_document(document_id: str, payload: DocumentDelete,
                                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_shared_write()
    _require_role(user, Role.REVIEWER)
    document_id = _id(document_id)
    visible = await _visible_shared_document(document_id, db)
    if visible['content_sha256'] != payload.expected_sha256:
        raise HTTPException(409, '资料版本已变化，请刷新目录')
    result = (await _request("POST", f"/api/v1/documents/{_id(document_id)}/withdraw",
        json={**payload.model_dump(), "reason": "authorization_revoked"})).json()
    for row in db.scalars(select(PublicRagSubmission).where(
            PublicRagSubmission.shared_document_id == document_id)):
        row.status = "withdrawn"
        row.events = [*(row.events or []), event_record("withdrawn", user.id, user.display_name,
            content_sha256=payload.expected_sha256)]
    db.commit()
    return result


def _require_role(user: User, role: Role):
    if user.role != role:
        raise HTTPException(403, "当前账号无权执行此操作")


def _rag_doc(payload):
    return payload.get("document", payload) if isinstance(payload, dict) else {}


def _ready_and_retrievable(document):
    return (document.get("state") == "ready" and document.get("retrievable") is True
            and isinstance(document.get("chunk_count"), int) and document["chunk_count"] > 0)


async def _visible_shared_document(document_id: str, db, *, historical=False):
    document_id = _id(document_id)
    payload = (await _request('GET', '/api/v1/documents')).json()
    visible = next((doc for doc in shared_catalog(db, payload.get('documents', []))
                    if doc['document_id'] == document_id), None)
    if visible is None:
        if historical:
            doc = next((doc for doc in payload.get('documents', []) if doc.get('id') == document_id
                        and doc.get('state') == 'withdrawn'
                        and doc.get('scope') in _RAG_SCOPES), None)
            related = list(db.scalars(select(PublicRagSubmission).where(
                PublicRagSubmission.shared_document_id == document_id)))
            if doc and (not related or any(row.status in {'published', 'withdrawn'}
                    and row.content_sha256 == doc.get('sha256') for row in related)):
                return {**doc, 'document_id': document_id, 'content_sha256': doc['sha256']}
        raise HTTPException(404, '公共资料不存在或当前不可见')
    return visible


@router.get("/library/documents", dependencies=[assistant_user])
async def public_library_documents(db: Session = Depends(get_db)):
    """List the same approved and existing imported shared sources used by tools."""
    response = await _request("GET", "/api/v1/documents")
    return {"documents": shared_catalog(db, response.json().get("documents", [])),
            "read_only": settings.RAG_SHARED_READ_ONLY}


@router.post("/documents/{document_id}/public-submission", status_code=201,
             dependencies=[assistant_user])
async def submit_public_document(document_id: str, user: User = Depends(get_current_user),
                                db: Session = Depends(get_db)):
    _require_shared_write()
    document_id = _id(document_id)
    personal = _rag_doc((await _request("GET", f"/api/v1/documents/{document_id}",
                                        user_id=user.id)).json())
    sha = personal.get("sha256")
    if not _ready_and_retrievable(personal) or not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise HTTPException(409, "只有处理完成、可检索且含有片段的个人资料才能申请")
    row = db.scalar(select(PublicRagSubmission).where(
        PublicRagSubmission.owner_id == user.id,
        PublicRagSubmission.personal_document_id == document_id))
    if row and row.status in {"pending", "publishing", "published"}:
        return serialize(row)
    now_event = event_record("submitted", user.id, user.display_name,
                             content_sha256=sha, title=personal.get("name") or personal.get("filename") or "未命名资料")
    if row:
        if row.content_sha256 != sha:
            raise HTTPException(409, "个人文件内容版本已变化，请重新上传后再申请")
        row.status = "pending"
        row.rejection_reason = ""
        row.reviewer_id = None
        row.reviewer_name = None
        row.events = [*(row.events or []), now_event]
    else:
        row = PublicRagSubmission(owner_id=user.id, personal_document_id=document_id,
            content_sha256=sha, title=personal.get("name") or personal.get("filename") or "未命名资料",
            scope=personal.get("scope") or "business_rules", status="pending", events=[now_event])
        db.add(row)
    db.commit()
    db.refresh(row)
    return serialize(row)


@router.get("/public-submissions/mine", dependencies=[assistant_user])
def my_public_submissions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"submissions": [serialize(row) for row in list_owned(db, user.id)]}


@router.get("/public-submissions", dependencies=[Depends(require_role(Role.REVIEWER))])
def public_submissions(status: Literal["pending", "publishing", "published", "rejected"] = Query("pending"),
                       user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_role(user, Role.REVIEWER)
    rows = db.scalars(select(PublicRagSubmission).where(
        PublicRagSubmission.status == status).order_by(PublicRagSubmission.created_at,
        PublicRagSubmission.id)).all()
    return {"submissions": [serialize(row) for row in rows]}


@router.get("/public-submissions/{submission_id}/source",
            dependencies=[Depends(require_role(Role.REVIEWER))])
async def public_submission_source(submission_id: str, user: User = Depends(get_current_user),
                                  db: Session = Depends(get_db)):
    _require_role(user, Role.REVIEWER)
    try:
        submission_id = str(UUID(submission_id))
    except ValueError:
        raise HTTPException(404, "申请不存在") from None
    row = db.get(PublicRagSubmission, submission_id)
    if row is None:
        raise HTTPException(404, "申请不存在")
    response = await _request("GET", f"/api/v1/documents/{row.personal_document_id}/source",
                              user_id=row.owner_id)
    digest = hashlib.sha256(response.content).hexdigest()
    if digest != row.content_sha256:
        raise HTTPException(409, "个人原件版本与申请时不同，不能审批")
    return Response(content=response.content, media_type=response.headers.get("content-type", "application/octet-stream"),
        headers={"Content-Disposition": response.headers.get("content-disposition", f'inline; filename="{row.title}"'),
                 "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                 "Content-Security-Policy": "sandbox"})


@router.get("/public-submissions/{submission_id}/content",
            dependencies=[Depends(require_role(Role.REVIEWER))])
async def public_submission_content(submission_id: str, user: User = Depends(get_current_user),
                                   db: Session = Depends(get_db)):
    _require_role(user, Role.REVIEWER)
    try:
        submission_id = str(UUID(submission_id))
    except ValueError:
        raise HTTPException(404, "申请不存在") from None
    row = db.get(PublicRagSubmission, submission_id)
    if row is None:
        raise HTTPException(404, "申请不存在")
    return (await _request("GET", f"/api/v1/documents/{row.personal_document_id}/content",
                           user_id=row.owner_id)).json()


class PublicSubmissionRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/public-submissions/{submission_id}/reject",
             dependencies=[Depends(require_role(Role.REVIEWER))])
def reject_public_submission(submission_id: str, payload: PublicSubmissionRejection,
                             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_shared_write()
    _require_role(user, Role.REVIEWER)
    try:
        submission_id = str(UUID(submission_id))
    except ValueError:
        raise HTTPException(404, "申请不存在") from None
    row = db.get(PublicRagSubmission, submission_id)
    if row is None:
        raise HTTPException(404, "申请不存在")
    if row.owner_id == user.id:
        raise HTTPException(403, "申请人不能退回自己的公共资料")
    if row.status != "pending":
        raise HTTPException(409, "只有待审批申请可以退回")
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(422, "请填写退回原因")
    row.status = "rejected"
    row.reviewer_id = user.id
    row.reviewer_name = user.display_name
    row.rejection_reason = reason
    row.events = [*(row.events or []), event_record("rejected", user.id, user.display_name,
                                                     reason=row.rejection_reason)]
    db.commit()
    db.refresh(row)
    return serialize(row)


async def _wait_for_shared_document(document_id: str):
    deadline = asyncio.get_running_loop().time() + PUBLIC_INGEST_POLL_SECONDS
    while True:
        current = _rag_doc((await _request("GET", f"/api/v1/documents/{document_id}")).json())
        if current.get("state") == "failed":
            raise HTTPException(503, current.get("error") or "共享资料入库失败；申请保留，可由 Checker 重试")
        if _ready_and_retrievable(current):
            return current
        if asyncio.get_running_loop().time() >= deadline:
            raise HTTPException(504, "共享资料仍在处理中；申请已保留，请刷新待办后重试")
        await asyncio.sleep(PUBLIC_INGEST_POLL_INTERVAL)


@router.post("/public-submissions/{submission_id}/approve", status_code=200,
             dependencies=[Depends(require_role(Role.REVIEWER))])
async def approve_public_submission(submission_id: str, user: User = Depends(get_current_user),
                                   db: Session = Depends(get_db)):
    _require_shared_write()
    _require_role(user, Role.REVIEWER)
    try:
        submission_id = str(UUID(submission_id))
    except ValueError:
        raise HTTPException(404, "申请不存在") from None
    row = db.get(PublicRagSubmission, submission_id)
    if row is None:
        raise HTTPException(404, "申请不存在")
    if row.owner_id == user.id:
        raise HTTPException(403, "申请人不能审批自己的公共资料")
    if row.status == "published":
        return serialize(row)
    if row.status not in {"pending", "publishing"}:
        raise HTTPException(409, "只有待审批申请可以批准")
    row.status = "publishing"
    row.reviewer_id = user.id
    row.reviewer_name = user.display_name
    row.events = [*(row.events or []), event_record("approval_started", user.id, user.display_name)]
    db.commit()
    try:
        personal = _rag_doc((await _request("GET", f"/api/v1/documents/{row.personal_document_id}",
                                            user_id=row.owner_id)).json())
        if (personal.get("sha256") != row.content_sha256 or not _ready_and_retrievable(personal)):
            raise HTTPException(409, "个人资料状态或内容版本已变化，审批未发布")
        source = await _request("GET", f"/api/v1/documents/{row.personal_document_id}/source",
                                user_id=row.owner_id)
        content = source.content
        if hashlib.sha256(content).hexdigest() != row.content_sha256:
            raise HTTPException(409, "个人原件摘要与申请版本不一致，审批未发布")
        shared = None
        if row.shared_document_id:
            shared = _rag_doc((await _request("GET", f"/api/v1/documents/{row.shared_document_id}")).json())
        else:
            library = (await _request("GET", "/api/v1/documents")).json()
            shared = next((item for item in library.get("documents", [])
                           if isinstance(item, dict) and item.get("sha256") == row.content_sha256
                           and item.get("scope") == row.scope), None)
            if shared:
                row.shared_document_id = _id(shared.get("id", ""))
                db.commit()
        shared_id = str(shared.get("id")) if shared else ""
        if not shared:
            uploaded = (await _request("POST", "/api/v1/ingestions",
                files={"file": (row.title, content, source.headers.get("content-type", "application/octet-stream"))},
                data={"scope": row.scope})).json()
            shared = _rag_doc(uploaded)
            shared_id = _id(shared.get("id", ""))
            row.shared_document_id = shared_id
            db.commit()
        elif shared.get("state") == "withdrawn":
            shared = _rag_doc((await _request('POST', f'/api/v1/documents/{shared_id}/restore',
                json={'expected_sha256': row.content_sha256})).json())
        elif shared.get("state") == "failed":
            retried = (await _request("POST", f"/api/v1/documents/{shared_id}/retry")).json()
            shared = _rag_doc(retried)
        if not _ready_and_retrievable(shared):
            shared = await _wait_for_shared_document(shared_id)
        if shared.get("sha256") != row.content_sha256:
            raise HTTPException(409, "共享库返回的内容摘要不匹配，未发布")
        row.status = "published"
        row.shared_document_id = shared_id
        row.rejection_reason = ""
        row.events = [*(row.events or []), event_record("published", user.id, user.display_name,
            shared_document_id=shared_id, content_sha256=row.content_sha256)]
        db.commit()
        db.refresh(row)
        return serialize(row)
    except Exception as exc:
        db.rollback()
        current = db.get(PublicRagSubmission, submission_id)
        if current is not None and current.status == "publishing":
            current.status = "pending"
            current.events = [*(current.events or []), event_record("publication_failed", user.id,
                user.display_name, reason=str(getattr(exc, "detail", "共享资料发布失败"))[:1000])]
            db.commit()
        if isinstance(exc, HTTPException):
            raise
        logger.exception("public RAG publication failed submission=%s", submission_id)
        raise HTTPException(503, "共享资料复制或入库未完成，申请已保留；Checker 可重试") from None


@router.post("/documents", status_code=202, dependencies=[assistant_user])
async def ingest(
    file: UploadFile = File(...),
    scope: RagScope = Form("business_rules"),
    user: User = Depends(get_current_user),
):
    try:
        content = await file.read(50 * 1024 * 1024 + 1)
    finally:
        await file.close()
    if not content:
        raise HTTPException(422, "文件为空")
    if len(content) > 50 * 1024 * 1024:
        raise HTTPException(413, "文件超过上传大小限制")
    response = await _request(
        "POST", "/api/v1/ingestions", user_id=user.id,
        files={"file": (file.filename or "document", content, file.content_type or "application/octet-stream")},
        data={"scope": scope},
    )
    return _receipt(response.json())


@router.get("/documents/{document_id}", dependencies=[assistant_user])
async def document(document_id: str, user: User = Depends(get_current_user)):
    return (await _request("GET", f"/api/v1/documents/{_id(document_id)}", user_id=user.id)).json()


@router.post("/documents/{document_id}/retry", status_code=202, dependencies=[assistant_user])
async def retry(document_id: str, user: User = Depends(get_current_user)):
    result = (await _request("POST", f"/api/v1/documents/{_id(document_id)}/retry", user_id=user.id)).json()
    return _receipt(result)


@router.post('/documents/{document_id}/restore')
async def restore_personal_document(document_id: str, payload: DocumentDelete,
                                    user: User = Depends(get_current_user)):
    return (await _request('POST', f'/api/v1/documents/{_id(document_id)}/restore',
                           user_id=user.id, json=payload.model_dump())).json()


class RetrievalToggle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.put("/documents/{document_id}/retrieval", dependencies=[assistant_user])
async def toggle(document_id: str, payload: RetrievalToggle, user: User = Depends(get_current_user)):
    return (await _request("PUT", f"/api/v1/documents/{_id(document_id)}/retrieval",
                           user_id=user.id, json=payload.model_dump())).json()


@router.get("/documents/{document_id}/quality", dependencies=[assistant_user])
async def quality(document_id: str, user: User = Depends(get_current_user)):
    # Viewing one's saved text/report does not require a shared curator key.
    # This read-only view neither approves quality nor changes index visibility.
    result = (await _request("GET", f"/api/v1/documents/{_id(document_id)}/content", user_id=user.id)).json()
    return {"document": result["document"], "pages": result.get("pages", []),
            "notice": "解析结果需与原件核对；本页查看不构成质量批准或业务审批"}


@router.get("/documents/{document_id}/content", dependencies=[assistant_user])
async def content(document_id: str, chunk_id: str | None = None, user: User = Depends(get_current_user)):
    path = f"/api/v1/documents/{_id(document_id)}/content"
    if chunk_id:
        path += f"?chunk_id={_id(chunk_id)}"
    path += ('&' if '?' in path else '?') + 'include_withdrawn=true'
    return (await _request("GET", path, user_id=user.id)).json()


@router.get("/documents/{document_id}/source", dependencies=[assistant_user])
async def source(document_id: str, user: User = Depends(get_current_user)):
    response = await _request("GET", f"/api/v1/documents/{_id(document_id)}/source?include_withdrawn=true", user_id=user.id)
    return Response(content=response.content, media_type=response.headers.get("content-type", "application/octet-stream"), headers={"Content-Disposition": response.headers.get("content-disposition", "attachment"), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


async def _knowledge_result(payload: dict, user: User, path: str):
    if not isinstance(payload.get("query"), str) or not payload["query"].strip():
        raise HTTPException(422, "问题不能为空")
    scope = payload.get("scope", "business_rules")
    if scope not in _RAG_SCOPES:
        raise HTTPException(422, "知识库范围无效")
    payload = {**payload, "scope": scope, "sources": ["knowledge_base"], "purpose": "reference"}
    return _source_links((await _request("POST", path, user_id=user.id, json=payload)).json())


@router.post("/retrievals", dependencies=[assistant_user])
async def retrieval(payload: dict, user: User = Depends(get_current_user)):
    return await _knowledge_result(payload, user, "/api/v1/retrievals")


@router.post("/library/retrievals", dependencies=[assistant_user])
async def shared_retrieval(payload: dict, db: Session = Depends(get_db)):
    """Explicit public lookup; personal knowledge keeps its separate namespace."""
    query = payload.get("query")
    scope = payload.get("scope", "business_rules")
    top_k = payload.get("top_k", 6)
    if (not isinstance(query, str) or not query.strip() or len(query) > 4000
            or scope not in _RAG_SCOPES or type(top_k) is not int or not 1 <= top_k <= 8):
        raise HTTPException(422, "问题或知识库范围无效")
    catalog = (await _request("GET", "/api/v1/documents")).json().get("documents", [])
    visible = {item["document_id"]: item for item in shared_catalog(db, catalog)
               if item["status"] == "published" and item.get("scope") == scope}
    document_ids = payload.get("document_ids")
    if document_ids is not None:
        if not isinstance(document_ids, list) or not document_ids or not all(isinstance(value, str) for value in document_ids):
            raise HTTPException(422, "请选择有效公共资料")
        document_ids = list(dict.fromkeys(_id(value) for value in document_ids))
        if any(value not in visible for value in document_ids):
            raise HTTPException(404, "公共资料不存在或当前不可检索")
        visible = {value: visible[value] for value in document_ids}
    if not visible:
        return {"scope": scope, "sources": [], "evidence_status": "insufficient",
                "warnings": ["本轮没有可检索的公共资料；不能据此认定不存在相关规定。"]}
    result = (await _request("POST", "/api/v1/retrievals", json={
        "query": query, "scope": scope, "top_k": top_k,
        "document_ids": list(visible), "sources": ["knowledge_base"], "purpose": "reference",
    })).json()
    if result.get("scope") != scope or not isinstance(result.get("sources"), list):
        raise HTTPException(502, "检索返回范围或来源格式无效")
    for item in result["sources"]:
        version = visible.get(item.get("document_id"))
        if version is None or (item.get("content_sha256") and item["content_sha256"] != version["content_sha256"]):
            raise HTTPException(502, "检索来源不在可见公共资料版本中")
        item["content_sha256"] = version["content_sha256"]
    return _source_links(result, shared=True)
