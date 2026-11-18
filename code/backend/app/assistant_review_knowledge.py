"""Freeze review-actor library identity, not credentials or retrieved answers."""
import hashlib
import json
import re
from uuid import UUID

from . import models
from .assistant_rag_catalog import live_shared_catalog
from .assistant_rag_scope import personal_config, personal_request
from .config import settings

SCOPES = {'business_rules', 'law', 'project_design'}


def _documents(items):
    result = []
    for doc in items:
        document_id = doc.get('document_id') or doc.get('id')
        sha = doc.get('content_sha256') or doc.get('sha256')
        try:
            document_id = str(UUID(str(document_id)))
        except ValueError:
            continue
        if (doc.get('scope') not in SCOPES or doc.get('state') == 'withdrawn'
                or not isinstance(sha, str) or not re.fullmatch('[a-f0-9]{64}', sha)):
            continue
        result.append({'document_id': document_id, 'content_sha256': sha,
            'title': doc.get('title') or doc.get('name') or document_id,
            'scope': doc['scope'], 'state': doc.get('state'),
            'retrievable': doc.get('retrievable') is True})
    return sorted(result, key=lambda doc: doc['document_id'])


def grant_hash(grant):
    return hashlib.sha256(json.dumps({key: value for key, value in grant.items() if key != 'snapshot_hash'},
        sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def freeze_review_knowledge(db, actor_id):
    actor_id = actor_id if type(actor_id) is int and actor_id > 0 else None
    libraries = {}
    try:
        libraries['shared'] = {'owner_id': None, 'status': 'available', 'documents': _documents(live_shared_catalog(db))}
    except Exception:
        libraries['shared'] = {'owner_id': None, 'status': 'unavailable', 'documents': []}
    actor = db.get(models.User, actor_id) if actor_id else None
    if actor_id:
        personal = {'owner_id': actor_id, 'status': 'unavailable', 'documents': []}
        if actor and actor.is_active and actor.role in {models.Role.OPERATOR, models.Role.REVIEWER}:
            try:
                response = personal_request('GET', '/api/v1/documents', user_id=actor_id)
                personal.update(status='available', documents=_documents(response.json().get('documents', [])))
            except Exception:
                pass
        libraries['personal'] = personal
    result = {'schema_version': 1, 'actor_id': actor_id, 'libraries': libraries}
    result['snapshot_hash'] = grant_hash(result)
    return result


def review_knowledge_config(grant):
    """Reconstruct server-owned connections only for the frozen actor's grant."""
    if not isinstance(grant, dict) or grant.get('snapshot_hash') != grant_hash(grant):
        raise ValueError('审核知识库授权快照不匹配')
    connections = []
    warnings = []
    for library in ('personal', 'shared'):
        entry = grant.get('libraries', {}).get(library)
        if not entry:
            continue
        if entry.get('status') != 'available':
            warnings.append(f'{"本人个人" if library == "personal" else "公共"}资料目录本轮未取得，不代表资料不存在；其他授权库仍可使用。')
        if library == 'personal':
            actor_id = grant.get('actor_id')
            if type(actor_id) is not int or entry.get('owner_id') != actor_id:
                raise ValueError('个人资料身份与本次发审人不一致')
            from .database import SessionLocal
            with SessionLocal() as db:
                actor = db.get(models.User, actor_id)
                if not actor or not actor.is_active or actor.role not in {models.Role.OPERATOR, models.Role.REVIEWER}:
                    warnings.append('本次发审人的个人资料权限当前不可用，未读取其个人资料。')
                    continue
            try:
                base, headers = personal_config(actor_id)
            except ValueError:
                warnings.append('本人个人知识库连接本轮不可用，未改用其他人的资料；公共库继续。')
                continue
        else:
            base = settings.RAG_BASE_URL.rstrip('/')
            headers = {'Authorization': f'Bearer {settings.RAG_SERVICE_TOKEN}', 'Accept': 'application/json'}
            if not base or not settings.RAG_SERVICE_TOKEN:
                warnings.append('公共知识库连接本轮不可用，其他授权库继续。')
                continue
        connections.append({'base_url': base, 'headers': headers, 'library': library,
            'owner_id': entry['owner_id'], 'scope': 'all', 'documents': entry['documents'],
            'unavailable': entry['status'] != 'available'})
    if not connections:
        return None
    result = connections[0]
    result['warnings'] = warnings
    if len(connections) > 1:
        result['shared'] = connections[1]
    return result


def knowledge_affected_findings(previous, grant):
    """Existing failed items plus sources no longer in this actor's frozen set."""
    allowed = {(library, entry.get('owner_id'), doc['document_id'], doc['content_sha256'])
        for library, entry in (grant or {}).get('libraries', {}).items()
        for doc in entry.get('documents', []) if doc.get('retrievable') is True and doc.get('state') == 'ready'}
    affected = []
    def changed(value):
        if isinstance(value, list):
            return any(changed(item) for item in value)
        if not isinstance(value, dict):
            return False
        if value.get('document_id') and value.get('content_sha256'):
            library = value.get('library', 'shared')
            owner = value.get('owner_id') if library == 'personal' else None
            if (library, owner, value['document_id'], value['content_sha256']) not in allowed:
                return True
        return any(changed(item) for item in value.values())
    for finding in getattr(previous, 'findings', None) or []:
        if (finding.get('c1_review') or {}).get('service_error') or changed(finding):
            affected.append(finding['finding_id'])
    return affected
