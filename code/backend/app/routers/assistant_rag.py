"""Authenticated assistant proxy for the independent RAG service.

The browser only talks to the business backend; the RAG service token never
leaves this process.  This router deliberately mirrors the RAG v1 contract so
the UI can show real ingestion state and evidence without creating a second
knowledge-base implementation.
"""
from __future__ import annotations

import httpx
import logging
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

from ..config import settings
from ..models import Role, User
from ..security import get_current_user, require_role
from ..assistant_rag_scope import personal_config, verify_handshake, verify_namespace

router = APIRouter(
    prefix="/api/assistant/v1/rag",
    tags=["assistant-rag"],
    dependencies=[Depends(require_role(Role.REVIEWER, Role.OPERATOR))],
)

RagScope = Literal["business_rules", "project_design", "law"]
_RAG_SCOPES = set(RagScope.__args__)
logger = logging.getLogger(__name__)


def _config() -> tuple[str, dict[str, str]]:
    base = settings.RAG_BASE_URL.rstrip("/")
    if not base or not settings.RAG_SERVICE_TOKEN:
        raise HTTPException(503, "知识库服务未配置")
    return base, {"Authorization": f"Bearer {settings.RAG_SERVICE_TOKEN}", "Accept": "application/json"}


async def _request(method: str, path: str, *, user_id: int | None = None, **kwargs):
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


def _source_links(payload):
    for item in payload.get("sources", []):
        doc = _id(item["document_id"])
        root = f"/api/assistant/v1/rag/documents/{doc}"
        item["source_url"] = root + "/source"
        item["reader_url"] = root + "/content" + (
            f"?chunk_id={_id(item['chunk_id'])}" if item.get("chunk_id") else "")
    return payload


@router.get("/library/documents/{document_id}/content")
async def library_content(document_id: str, chunk_id: str | None = None, user: User = Depends(get_current_user)):
    # Shared rules remain a separate read-only source for task-bound chats.
    path = f"/api/v1/documents/{_id(document_id)}/content"
    if chunk_id:
        path += f"?chunk_id={_id(chunk_id)}"
    return (await _request("GET", path)).json()


@router.get("/library/documents/{document_id}/source")
async def library_source(document_id: str, user: User = Depends(get_current_user)):
    response = await _request("GET", f"/api/v1/documents/{_id(document_id)}/source")
    return Response(content=response.content, media_type=response.headers.get("content-type", "application/octet-stream"),
        headers={"Content-Disposition": response.headers.get("content-disposition", "attachment"),
                 "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


@router.get("/documents", dependencies=[Depends(require_role(Role.REVIEWER))])
async def documents(user: User = Depends(get_current_user)):
    response = await _request("GET", "/api/v1/documents", user_id=user.id)
    return response.json()


@router.post("/documents", status_code=202, dependencies=[Depends(require_role(Role.REVIEWER))])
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


@router.get("/documents/{document_id}", dependencies=[Depends(require_role(Role.REVIEWER))])
async def document(document_id: str, user: User = Depends(get_current_user)):
    return (await _request("GET", f"/api/v1/documents/{_id(document_id)}", user_id=user.id)).json()


@router.post("/documents/{document_id}/retry", status_code=202, dependencies=[Depends(require_role(Role.REVIEWER))])
async def retry(document_id: str, user: User = Depends(get_current_user)):
    result = (await _request("POST", f"/api/v1/documents/{_id(document_id)}/retry", user_id=user.id)).json()
    return _receipt(result)


class RetrievalToggle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.put("/documents/{document_id}/retrieval", dependencies=[Depends(require_role(Role.REVIEWER))])
async def toggle(document_id: str, payload: RetrievalToggle, user: User = Depends(get_current_user)):
    return (await _request("PUT", f"/api/v1/documents/{_id(document_id)}/retrieval",
                           user_id=user.id, json=payload.model_dump())).json()


@router.get("/documents/{document_id}/quality", dependencies=[Depends(require_role(Role.REVIEWER))])
async def quality(document_id: str, user: User = Depends(get_current_user)):
    # Viewing one's saved text/report does not require a shared curator key.
    # This read-only view neither approves quality nor changes index visibility.
    result = (await _request("GET", f"/api/v1/documents/{_id(document_id)}/content", user_id=user.id)).json()
    return {"document": result["document"], "pages": result.get("pages", []),
            "notice": "解析结果需与原件核对；本页查看不构成质量批准或业务审批"}


@router.get("/documents/{document_id}/content", dependencies=[Depends(require_role(Role.REVIEWER))])
async def content(document_id: str, chunk_id: str | None = None, user: User = Depends(get_current_user)):
    path = f"/api/v1/documents/{_id(document_id)}/content"
    if chunk_id:
        path += f"?chunk_id={_id(chunk_id)}"
    return (await _request("GET", path, user_id=user.id)).json()


@router.get("/documents/{document_id}/source", dependencies=[Depends(require_role(Role.REVIEWER))])
async def source(document_id: str, user: User = Depends(get_current_user)):
    response = await _request("GET", f"/api/v1/documents/{_id(document_id)}/source", user_id=user.id)
    return Response(content=response.content, media_type=response.headers.get("content-type", "application/octet-stream"), headers={"Content-Disposition": response.headers.get("content-disposition", "attachment"), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


async def _knowledge_result(payload: dict, user: User, path: str):
    if not isinstance(payload.get("query"), str) or not payload["query"].strip():
        raise HTTPException(422, "问题不能为空")
    scope = payload.get("scope", "business_rules")
    if scope not in _RAG_SCOPES:
        raise HTTPException(422, "知识库范围无效")
    payload = {**payload, "scope": scope, "sources": ["knowledge_base"], "purpose": "reference"}
    return _source_links((await _request("POST", path, user_id=user.id, json=payload)).json())


@router.post("/retrievals", dependencies=[Depends(require_role(Role.REVIEWER))])
async def retrieval(payload: dict, user: User = Depends(get_current_user)):
    return await _knowledge_result(payload, user, "/api/v1/retrievals")
