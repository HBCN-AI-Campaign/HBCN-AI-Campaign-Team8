"""One projection of existing shared-library identity; never creates approvals."""
from types import SimpleNamespace
import re

import httpx
from sqlalchemy import select

from .assistant_rag_submissions import PublicRagSubmission
from .config import settings


def shared_catalog(db, documents: list[dict]) -> list[dict]:
    submissions = list(db.scalars(select(PublicRagSubmission)))
    result = []
    for doc in documents:
        if doc.get('scope') not in {'law', 'business_rules', 'project_design'} or doc.get('state') == 'withdrawn':
            continue
        related = [row for row in submissions if row.shared_document_id == doc.get('id')]
        approved = next((row for row in related if row.status == 'published'
                         and row.content_sha256 == doc.get('sha256')), None)
        # A copy created by an unfinished approval is not a legacy import.
        if related and not approved:
            continue
        ready = doc.get('state') == 'ready' and doc.get('retrievable') is True and doc.get('chunk_count', 0) > 0
        initialized = bool(approved and any(event.get('action') == 'development_initialization_import'
                           and event.get('approval_performed') is False for event in (approved.events or [])))
        checker = bool(approved and approved.reviewer_id is not None and not initialized)
        result.append({**doc, 'document_id': doc['id'], 'content_sha256': doc.get('sha256'),
                       'title': approved.title if approved else doc.get('name', doc['id']),
                       'status': 'published' if ready else 'unavailable',
                       'source_kind': 'system' if initialized else 'published' if checker else 'legacy',
                       'origin': '开发初始化（用户授权）' if initialized else 'Checker批准' if checker else '历史共享导入',
                       'approval_status': 'approved' if checker else 'not_applicable'})
    return result


def live_shared_catalog(db):
    if not settings.RAG_BASE_URL or not settings.RAG_SERVICE_TOKEN:
        raise ValueError('共享知识库尚未配置')
    response = httpx.get(settings.RAG_BASE_URL.rstrip('/') + '/api/v1/documents',
                        headers={'Authorization': f'Bearer {settings.RAG_SERVICE_TOKEN}'},
                        timeout=settings.RAG_REQUEST_TIMEOUT)
    response.raise_for_status()
    return shared_catalog(db, response.json().get('documents', []))


def trusted_shared_document(db, document_id: str, content_sha256: str | None):
    """Validate an exact version against the live shared endpoint, without providers."""
    item = next((item for item in live_shared_catalog(db)
                 if item['document_id'] == document_id and (content_sha256 is None or item['content_sha256'] == content_sha256)
                 and isinstance(item['content_sha256'], str) and re.fullmatch(r'[a-f0-9]{64}', item['content_sha256'])
                 and item['status'] == 'published'), None)
    return SimpleNamespace(**item) if item else None
