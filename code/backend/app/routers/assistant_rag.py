"""Authenticated assistant proxy for the independent RAG service.

The browser only talks to the business backend; the RAG service token never
leaves this process.  This router deliberately mirrors the RAG v1 contract so
the UI can show real ingestion state and evidence without creating a second
knowledge-base implementation.
"""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from typing import Literal

from ..config import settings
from ..models import Role, User
from ..security import get_current_user, require_role

router = APIRouter(
    prefix="/api/assistant/v1/rag",
    tags=["assistant-rag"],
    dependencies=[Depends(require_role(Role.REVIEWER))],
)

RagScope = Literal["business_rules", "project_design", "law"]
_RAG_SCOPES = set(RagScope.__args__)


def _config() -> tuple[str, dict[str, str]]:
    base = settings.RAG_BASE_URL.rstrip("/")
    if not base or not settings.RAG_SERVICE_TOKEN:
        raise HTTPException(503, "知识库服务未配置")
    return base, {"Authorization": f"Bearer {settings.RAG_SERVICE_TOKEN}", "Accept": "application/json"}


async def _request(method: str, path: str, **kwargs):
    base, headers = _config()
    supplied = kwargs.pop("headers", {})
    try:
        async with httpx.AsyncClient(timeout=settings.RAG_REQUEST_TIMEOUT) as client:
            response = await client.request(method, f"{base}{path}", headers={**headers, **supplied}, **kwargs)
    except httpx.RequestError:
        raise HTTPException(503, "知识库服务暂时不可达") from None
    if response.status_code >= 400:
        detail = response.json().get("detail", "知识库请求失败") if response.headers.get("content-type", "").startswith("application/json") else "知识库请求失败"
        raise HTTPException(response.status_code, detail)
    return response


@router.get("/documents")
async def documents(user: User = Depends(get_current_user)):
    del user
    response = await _request("GET", "/api/v1/documents")
    return response.json()


@router.post("/documents", status_code=202)
async def ingest(
    file: UploadFile = File(...),
    scope: RagScope = Form("business_rules"),
    user: User = Depends(get_current_user),
):
    del user
    content = await file.read()
    if not content:
        raise HTTPException(422, "文件为空")
    response = await _request(
        "POST", "/api/v1/ingestions",
        files={"file": (file.filename or "document", content, file.content_type or "application/octet-stream")},
        data={"scope": scope},
    )
    return response.json()


@router.get("/documents/{document_id}")
async def document(document_id: str, user: User = Depends(get_current_user)):
    del user
    return (await _request("GET", f"/api/v1/documents/{document_id}")).json()


@router.get("/documents/{document_id}/quality")
async def quality(document_id: str, user: User = Depends(get_current_user)):
    del user
    headers = {"X-Document-Review-Key": settings.RAG_DOCUMENT_REVIEW_KEY} if settings.RAG_DOCUMENT_REVIEW_KEY else {}
    return (await _request("GET", f"/api/v1/documents/{document_id}/quality", headers=headers)).json()


@router.get("/documents/{document_id}/content")
async def content(document_id: str, chunk_id: str | None = None, user: User = Depends(get_current_user)):
    del user
    path = f"/api/v1/documents/{document_id}/content"
    if chunk_id:
        path += f"?chunk_id={chunk_id}"
    return (await _request("GET", path)).json()


@router.get("/documents/{document_id}/source")
async def source(document_id: str, user: User = Depends(get_current_user)):
    del user
    response = await _request("GET", f"/api/v1/documents/{document_id}/source")
    return Response(content=response.content, media_type=response.headers.get("content-type", "application/octet-stream"), headers={"Content-Disposition": response.headers.get("content-disposition", "inline"), "Cache-Control": "no-store"})


@router.post("/retrievals")
async def retrieval(payload: dict, user: User = Depends(get_current_user)):
    del user
    if not isinstance(payload.get("query"), str) or not payload["query"].strip():
        raise HTTPException(422, "问题不能为空")
    scope = payload.get("scope", "business_rules")
    if scope not in _RAG_SCOPES:
        raise HTTPException(422, "知识库范围无效")
    payload = {**payload, "scope": scope, "sources": ["knowledge_base"], "purpose": "reference"}
    return (await _request("POST", "/api/v1/retrievals", json=payload)).json()
