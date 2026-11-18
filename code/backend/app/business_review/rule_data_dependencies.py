"""Load the exact approved shared source versions bound to a rule revision."""
from __future__ import annotations

import hashlib
from uuid import UUID

import httpx

from ..config import settings


class DependencyUnavailable(ValueError):
    pass


def _task_text(task) -> str:
    values = []
    for document in getattr(task, "documents", []) or []:
        fields = getattr(document, "fields", None) or {}
        for key, value in fields.items():
            if key.startswith("_"):
                continue
            if isinstance(value, str):
                values.append(f"{key}: {value}")
            elif isinstance(value, (int, float)):
                values.append(f"{key}: {value}")
            elif isinstance(value, list):
                values.extend(f"{key}: {item}" for item in value if isinstance(item, (str, int, float)))
    return " ".join(values)


def load_rule_data_dependency(dependency: dict, task) -> dict:
    """Retrieve relevant passages from the exact published UUID+SHA only."""
    document_id = str(UUID(str(dependency["document_id"])))
    expected_sha = dependency["content_sha256"]
    from ..assistant_rag_submissions import validate_published_document
    from ..database import SessionLocal

    with SessionLocal() as db:
        submission = validate_published_document(db, document_id, expected_sha)
        if submission is None:
            raise DependencyUnavailable("绑定的公共资料未发布，或其资料编号/版本已变化")
        title = submission.title

    base = (settings.RAG_BASE_URL or "").rstrip("/")
    if not base or not settings.RAG_SERVICE_TOKEN:
        raise DependencyUnavailable("公共知识库服务未配置，绑定资料暂不可用")
    query = " ".join(str(dependency.get(key) or "") for key in ("purpose", "applicability"))
    query = f"{query} {_task_text(task)}".strip()
    response = httpx.post(
        f"{base}/api/v1/retrievals",
        headers={"Authorization": f"Bearer {settings.RAG_SERVICE_TOKEN}", "Accept": "application/json"},
        json={"query": query, "scope": "all", "top_k": 8, "document_ids": [document_id]},
        timeout=settings.ASSISTANT_RAG_REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    sources = payload.get("sources") if isinstance(payload, dict) else None
    passages = []
    used = 0
    for source in sources if isinstance(sources, list) else []:
        if not isinstance(source, dict):
            continue
        if str(source.get("document_id") or "") != document_id:
            raise DependencyUnavailable("检索返回了未绑定的公共资料，未使用该结果")
        if source.get("content_sha256") != expected_sha:
            raise DependencyUnavailable("检索返回的公共资料版本与绑定版本不匹配")
        text = str(source.get("content") or "").strip()
        if not text:
            continue
        remaining = 12000 - used
        if remaining <= 0:
            break
        text = text[:remaining]
        page = source.get("page")
        chunk_id = source.get("chunk_id")
        passages.append({"page": page if type(page) is int and page > 0 else None,
            "chunk_id": str(chunk_id) if chunk_id else None, "text": text,
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()})
        used += len(text)
    if not passages:
        raise DependencyUnavailable("绑定的公共资料中没有检索到可用片段")
    reader = f"/api/assistant/v1/rag/library/documents/{document_id}/content"
    return {
        "document_id": document_id,
        "content_sha256": expected_sha,
        "title": title,
        "purpose": dependency["purpose"],
        "applicability": dependency["applicability"],
        "status": "loaded",
        "passages": [{**passage, "source_url": f"{reader}?chunk_id={passage['chunk_id']}" if passage["chunk_id"] else reader,
                      "reader_url": f"{reader}?chunk_id={passage['chunk_id']}" if passage["chunk_id"] else reader}
                     for passage in passages],
    }
