"""Assistant-only source attribution, independent of RAG retrieval internals.

References prove membership in this run's tool payload, not semantic correctness.
IDs are assigned by the server, never inferred from model-written URLs/titles.
"""
from __future__ import annotations

import re

REFERENCE = re.compile(r'\[([EW][0-9]+)\]')


def prepare_evidence(retrieved: list[dict], experts: list[dict]) -> list[dict]:
    experts = experts[:3]
    candidates = retrieved[:20 - len(experts)] + experts
    prepared = []
    reference = 0
    for item in candidates:
        if item.get('type') != 'expert':
            reference += 1
        prepared.append({
            'type': str(item.get('type') or 'evidence')[:40],
            'id': str(item.get('id') or '')[:160],
            'reference_id': f'E{reference}' if item.get('type') != 'expert' else None,
            'text': str(item.get('text') or '')[:4000],
            'source': str(item.get('source') or '')[:500],
            'page': item.get('page'),
            **{key: item[key] for key in ('document_id', 'chunk_id', 'source_url', 'reader_url', 'doc_code', 'pdf_file', 'library', 'content_sha256', 'workspace_reference_id', 'source_range', 'source_sha256', 'text_sha256')
               if item.get(key) is not None},
        })
    return prepared


def cited_sources(answer: str, evidence: list[dict], *, tool_used: bool) -> tuple[list[dict], bool]:
    """Return cited sources in first appearance order, and whether all IDs resolve."""
    refs = list(dict.fromkeys(match.group(1) for match in REFERENCE.finditer(answer)))
    available = {item['reference_id']: item for item in evidence
                 if item.get('reference_id') and item.get('type') != 'expert'} if tool_used else {}
    if any(ref not in available for ref in refs):
        return [], False
    return [{
        'id': ref, 'reference_id': ref, 'source_id': available[ref]['id'],
        'evidence_type': available[ref]['type'],
        'label': available[ref]['source'], 'source': available[ref]['source'],
        'detail': available[ref]['text'][:180], 'page': available[ref].get('page'),
        **{key: available[ref][key] for key in ('document_id', 'chunk_id', 'source_url', 'reader_url', 'doc_code', 'pdf_file', 'library', 'content_sha256', 'workspace_reference_id', 'source_range', 'source_sha256', 'text_sha256')
           if available[ref].get(key) is not None},
    } for ref in refs], True


def resolve_workspace_evidence(reference_ids, scope, *, db=None):
    """Re-read server receipts; a runtime ID alone cannot supply source content."""
    if not scope or not isinstance(reference_ids, list):
        return []
    from .assistant_models import AssistantEvent, AssistantRun
    from .assistant_service import task_for_user
    from . import models
    from .business_review.adapter import document_path
    from .parsing.cache import file_digest
    from .database import SessionLocal
    own = db is None
    db = db or SessionLocal()
    try:
        run = db.get(AssistantRun, scope['run_id'])
        user = db.get(models.User, scope['user_id'])
        if (not run or not user or run.session_id != scope['session_id']
                or run.user_id != user.id):
            return []
        task = task_for_user(db, user, scope['task_code'])
        if task is None:
            return []
        prepared = []
        source_digests = {}
        for ref in dict.fromkeys(ref for ref in reference_ids if isinstance(ref, str)):
            if not re.fullmatch(r'W[1-9][0-9]*', ref):
                continue
            event = db.get(AssistantEvent, int(ref[1:]))
            if (not event or event.session_id != run.session_id or event.run_id != run.id):
                continue
            payload = event.payload or {}
            source = payload.get('source') or {}
            if (payload.get('event') != 'workspace_evidence' or payload.get('version') != 1
                    or payload.get('user_id') != user.id or payload.get('task_id') != task.id
                    or payload.get('task_code') != task.task_code):
                continue
            document = db.query(models.Document.id, models.Document.task_id,
                                models.Document.doc_code, models.Document.pdf_file).filter(
                                    models.Document.id == source.get('document_id')).first()
            path = document_path(document.pdf_file) if document else None
            if (not document or document.task_id != task.id or document.doc_code != source.get('doc_code')
                    or path is None or not path.is_file() or not source.get('source_sha256')):
                continue
            if path not in source_digests:
                source_digests[path] = file_digest(path)
            if source_digests[path] != source['source_sha256']:
                continue
            text = source.get('text')
            span = source.get('source_range') or {}
            if (span.get('unit') != 'unicode_codepoint' or span.get('basis') != 'source_chunk'
                    or span.get('chunk_id') != source.get('id')
                    or any(type(span.get(key)) is not int for key in ('start', 'end', 'total_chars'))
                    or not 0 <= span['start'] < span['end'] <= span['total_chars']
                    or not isinstance(text, str) or span['end'] - span['start'] != len(text)
                    or type(source.get('page')) is not int or source['page'] < 1):
                continue
            import hashlib
            if (not isinstance(text, str) or not text.strip()
                    or hashlib.sha256(text.encode('utf-8')).hexdigest() != source.get('text_sha256')):
                continue
            prepared.append({**source, 'id': f'workspace:{event.id}', 'reference_id': ref,
                             'chunk_id': source['id'], 'type': 'document',
                             'content_sha256': source['source_sha256'],
                             'workspace_reference_id': ref,
                             'source': source['source'] + ' · 已读取原文节选'})
        return prepared
    finally:
        if own:
            db.close()
