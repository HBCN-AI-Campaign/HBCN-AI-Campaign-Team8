"""Load bound source versions within the actual review actor's libraries."""
from __future__ import annotations

import hashlib
import re
from uuid import UUID

import httpx

from ..config import settings
from ..assistant_contract import ASSISTANT_RAG_QUERY_MAX_CHARS
from .verifications import field_decisions


class DependencyUnavailable(ValueError):
    def __init__(self, message, *, status="unavailable"):
        super().__init__(message)
        self.status = status
        self.title = None


_MAX_QUERIES = 4
_PARTY_FIELDS = {
    'borrower', 'remitter', 'payee', 'beneficiary', 'buyer', 'seller', 'shipper',
    'consignee', 'applicant', 'supplier', 'payer', 'receiver', 'sender',
    'notify_party', 'lender', 'name', 'name_local', 'short_name',
    'bank', 'remitter_bank', 'payee_bank', 'beneficiary_bank', 'lender_branch',
}
_ROW_CONTAINERS = {'value', 'rows', 'items', 'borrowers', 'borrower_allocations', 'tranches'}
_RETRIEVAL_NOTICE = (
    '以下仅为指定版本资料的候选片段，不代表全量资料或完整名单核验；'
    '输入仅含当前结构化待查主体、国别、日期等事实，未扫描材料全部正文。'
    '没有检索到某主体或日期，不等于其不在名单或已符合规则，须结合片段适用范围判断。'
)


def _fact_kind(key: str) -> str | None:
    """Known lookup dimensions, never contract prose or all raw task fields."""
    key = key.lower()
    if key in _PARTY_FIELDS or (key.endswith('_name') and key.split('_')[0] in _PARTY_FIELDS):
        return 'party'
    if (key in {'country', 'region', 'jurisdiction', 'nationality', 'destination'}
            or key.startswith('country_of_') or key.endswith(('_country', '_region', '_jurisdiction'))):
        return 'jurisdiction'
    if key == 'date' or key.endswith('_date'):
        return 'date'
    if key in {'currency', 'allowed_currencies'} or key.endswith('_currency'):
        return 'currency'
    if key in {'swift', 'bic', 'bank_code', 'swift_code', 'bic_code'} or key.endswith(('_bank_code', '_swift', '_bic')):
        return 'bank_code'
    return None


def _lookup_facts(task) -> list[tuple[str, str]]:
    from .service import case_customer_identity

    facts, seen = [], set()

    def add(path, kind, value):
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            return
        text = re.sub(r'\s+', ' ', str(value)).strip()
        identity = (kind, text)
        if text and identity not in seen:
            seen.add(identity)
            facts.append((path, text))

    def collect(path, key, value):
        kind = _fact_kind(key)
        if kind is None and key not in _ROW_CONTAINERS:
            return
        if kind and isinstance(value, (str, int, float)):
            add(path, kind, value)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                collect(f'{path}[{index}]', key, item)
        elif isinstance(value, dict):
            # Typed rows may wrap values; source/candidate/audit text is not a
            # current fact and must never reintroduce an edited-away old value.
            for child_key, child in value.items():
                if child_key in _ROW_CONTAINERS or _fact_kind(child_key):
                    collect(f'{path}.{child_key}', key if child_key == 'value' else child_key, child)

    for key, value in case_customer_identity(task).items():
        if key != 'case_customer_no':
            add(f'case.{key}', 'party', value)
    for key in ('drawdown_date', 'drawdown_currency'):
        collect(f'case.{key}', key, getattr(task, key, None))
    for index, document in enumerate(getattr(task, 'documents', []) or []):
        source = str(getattr(document, 'doc_code', None) or f'document[{index}]')
        for key, decision in sorted(field_decisions(document).items()):
            collect(f'{source}.{key}', key, decision['working_value'])
    return facts


def _dependency_queries(dependency: dict, task, rule: dict, title: str) -> tuple[list[str], int, bool]:
    """Pack whole current facts, not the first 4,000 chars of a whole case."""
    base = '\n'.join(str(dependency.get(key) or '').strip() for key in ('purpose', 'applicability')).strip()
    facts = _lookup_facts(task)
    fact_lines = [f'{path}: {value}' for path, value in facts]
    uses_short_context = False
    if not base:
        rule_context = list(dict.fromkeys(str(rule.get(key) or '').strip()
                            for key in ('description', 'ai_prompt') if rule.get(key)))
        full_context = '\n'.join(rule_context)
        available = ASSISTANT_RAG_QUERY_MAX_CHARS - max((len(line) + 1 for line in fact_lines), default=0)
        base = next((value for value in (full_context, *rule_context, title)
                     if value and len(value) <= available), '')
        uses_short_context = bool(full_context and base != full_context)
    if not base or len(base) > ASSISTANT_RAG_QUERY_MAX_CHARS:
        raise DependencyUnavailable('规则语境与待查事实超出检索上限，未截断发送')
    queries, current = [], base
    for line in fact_lines:
        if len(base) + 1 + len(line) > ASSISTANT_RAG_QUERY_MAX_CHARS:
            raise DependencyUnavailable('单个当前待查主体或事实超出检索上限，未截断；本规则资料覆盖不足')
        if len(current) + 1 + len(line) > ASSISTANT_RAG_QUERY_MAX_CHARS:
            queries.append(current)
            current = base
        current += '\n' + line
    queries.append(current)
    if len(queries) > _MAX_QUERIES:
        raise DependencyUnavailable('当前待查事实超过四次有限检索预算，未省略后续主体；本规则资料覆盖不足')
    return queries, len(facts), uses_short_context


def load_rule_data_dependency(dependency: dict, task, *, rule: dict | None = None) -> dict:
    """Retrieve exact library/owner/UUID/SHA; never borrow an owner's identity."""
    document_id = str(UUID(str(dependency["document_id"])))
    expected_sha = dependency["content_sha256"]
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_sha):
        raise DependencyUnavailable("规则缺少已冻结的资料版本")
    library = dependency.get('library', 'shared')
    grant = getattr(task, 'review_knowledge', None)
    actor_id = grant.get('actor_id') if isinstance(grant, dict) else None
    if library not in {'personal', 'shared'}:
        raise DependencyUnavailable('规则绑定的资料库区无效')
    if library == 'personal' and (type(actor_id) is not int or actor_id <= 0
            or dependency.get('owner_id') != actor_id):
        raise DependencyUnavailable('本规则依赖其他经办人的个人资料或缺少本次发审身份，请补入或重新绑定本人有权使用的资料')
    if isinstance(grant, dict):
        available = (grant.get('libraries') or {}).get(library) or {}
        if library == 'personal' and available.get('owner_id') != actor_id:
            raise DependencyUnavailable('本次审核未获本人个人资料读取身份')
        if available.get('status') != 'available':
            raise DependencyUnavailable('本次审核未取得所绑定资料库的可用目录，请稍后重试')
        if not any(item.get('document_id') == document_id and item.get('content_sha256') == expected_sha
                   for item in available.get('documents') or []):
            raise DependencyUnavailable('绑定资料不在本次经办人的可用资料版本中，可能已删除、变更或不具备权限')
    from ..assistant_rag_submissions import validate_published_document
    from ..assistant_rag_catalog import trusted_shared_document
    from ..database import SessionLocal

    with SessionLocal() as db:
        if library == 'personal' or isinstance(grant, dict):
            from ..assistant_rule_data_sources import validated_rule_data_document
            try:
                submission = validated_rule_data_document(db, dependency, actor_id)
            except ValueError as exc:
                raise DependencyUnavailable(str(exc)) from None
        else:
            submission = validate_published_document(db, document_id, expected_sha)
            if submission is None:
                try:
                    submission = trusted_shared_document(db, document_id, expected_sha)
                except (httpx.HTTPError, ValueError):
                    raise DependencyUnavailable("公共资料目录暂时无法读取，请稍后重试") from None
        if submission is None:
            raise DependencyUnavailable("绑定的公共资料未发布，或其资料编号/版本已变化")
        title = submission.title

    try:
        if library == 'personal':
            return _retrieve_bound_document(dependency, task, rule or {}, document_id, expected_sha, title,
                                            library=library, actor_id=actor_id)
        return _retrieve_bound_document(dependency, task, rule or {}, document_id, expected_sha, title)
    except DependencyUnavailable as exc:
        exc.title = title
        raise
    except (httpx.HTTPError, ValueError):
        exc = DependencyUnavailable("绑定资料读取失败，请稍后重试")
        exc.title = title
        raise exc from None


def _retrieve_bound_document(dependency, task, rule, document_id, expected_sha, title, *, library='shared', actor_id=None):
    base = (settings.RAG_BASE_URL or "").rstrip("/")
    if library == 'shared' and (not base or not settings.RAG_SERVICE_TOKEN):
        raise DependencyUnavailable("公共知识库服务未配置，绑定资料暂不可用")
    queries, fact_count, uses_short_context = _dependency_queries(dependency, task, rule, title)
    passages, seen, empty_queries, warnings = [], set(), [], []
    used, output_limited = 0, False
    for query_index, query in enumerate(queries, start=1):
        body = {"query": query, "scope": "all", "top_k": 8, "document_ids": [document_id]}
        if library == 'personal':
            from ..assistant_rag_scope import personal_request
            response = personal_request('POST', '/api/v1/retrievals', user_id=actor_id, json=body)
        else:
            response = httpx.post(
                f"{base}/api/v1/retrievals",
                headers={"Authorization": f"Bearer {settings.RAG_SERVICE_TOKEN}", "Accept": "application/json"},
                json=body, timeout=settings.ASSISTANT_RAG_REQUEST_TIMEOUT,
            )
        response.raise_for_status()
        payload = response.json()
        sources = payload.get('sources') if isinstance(payload, dict) else None
        if not isinstance(sources, list):
            raise DependencyUnavailable('绑定资料检索未返回有效片段列表')
        if not any(isinstance(source, dict) and str(source.get('content') or '').strip() for source in sources):
            empty_queries.append(query_index)
        service_warnings = payload.get('warnings')
        if isinstance(service_warnings, list):
            warnings.extend(item for item in service_warnings if isinstance(item, str))
        for source in sources:
            if not isinstance(source, dict):
                continue
            if str(source.get('document_id') or '') != document_id:
                raise DependencyUnavailable('检索返回了未绑定的资料，未使用该结果')
            if source.get('content_sha256') != expected_sha:
                raise DependencyUnavailable('检索返回的资料版本与绑定版本不匹配')
            text = str(source.get('content') or '').strip()
            if not text:
                continue
            raw_page, chunk_id = source.get('page'), source.get('chunk_id')
            page = raw_page if type(raw_page) is int and raw_page > 0 else None
            identity = (page, str(chunk_id or ''), text)
            if identity in seen:
                continue
            seen.add(identity)
            remaining = 12000 - used
            if len(text) > remaining:
                output_limited = True
                continue  # Do not turn a cut quotation into apparently full evidence.
            passages.append({'page': page,
                'chunk_id': str(chunk_id) if chunk_id else None, 'text': text,
                'text_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()})
            used += len(text)
    if not passages:
        raise DependencyUnavailable(
            '绑定的资料中没有取得可用片段；未命中不能作为名单排除或规则通过依据',
            status='unavailable' if output_limited else 'no_match',
        )
    notice = _RETRIEVAL_NOTICE
    if uses_short_context:
        notice += '检索使用可完整发送的规则说明或资料标题，完整审核提示词仍用于判断。'
    if empty_queries:
        notice += '部分当前事实查询未取得片段，覆盖仍有缺口。'
    if output_limited:
        notice += '返回片段超过本轮证据预算，未截断引用，覆盖不完整。'
    if warnings:
        notice += '检索服务说明：' + '；'.join(dict.fromkeys(warnings))
    source = '/api/assistant/v1/rag/' + ('library/' if library == 'shared' else '') + f'documents/{document_id}'
    reader = f"{source}/content"
    for passage in passages:
        identity = f"{library}:{actor_id if library == 'personal' else ''}:{document_id}:{expected_sha}:{passage['page']}:{passage['chunk_id']}:{passage['text_sha256']}"
        passage["external_source_ref"] = "KB-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return {
        "document_id": document_id,
        "library": library,
        "owner_id": actor_id if library == 'personal' else None,
        "content_sha256": expected_sha,
        "title": title,
        "purpose": dependency.get("purpose") or "",
        "applicability": dependency.get("applicability") or "",
        "status": "loaded",
        "retrieval_coverage": {"query_count": len(queries), "effective_fact_count": fact_count,
            "empty_query_indexes": empty_queries, "output_limited": output_limited,
            "exhaustive": False},
        "passages": [{**passage, "retrieval_notice": notice,
                      "source_url": f"{source}/source",
                      "reader_url": f"{reader}?chunk_id={passage['chunk_id']}" if passage["chunk_id"] else reader}
                     for passage in passages],
    }
