"""DeepSeek initial review; explicit complex issues get one GLM review via the same SDK.

A node decision grants no loan approval; source facts and original computations stay recorded.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
from html import unescape
from copy import deepcopy
from dataclasses import dataclass, field

VERSION = "c1-material-groups-v5-original-pages-20261112"

ANALYSIS_ISSUE_MESSAGES = {
    "incomplete_group_result": "SDK子规则结果缺失或格式不完整",
    "inconsistent_group_result": "SDK分组状态与子规则状态矛盾",
    "unsupported_subrule_evidence": "SDK子规则引用未能匹配来源证据",
    "unsupported_evidence": "SDK结论未能引用并匹配来源证据",
}


class ReviewInputMismatch(ValueError):
    """A response for different inputs cannot be applied to this review."""


@dataclass(frozen=True)
class Question:
    id: str
    proposition: str


@dataclass
class C1Client:
    """Execution receipts for this review; all inference uses the shared SDK."""
    calls: list = field(default_factory=list)
    authorized_documents: list | None = None
    review_model: str = "deepseek-v4.1-flash"
    allow_escalation: bool = True


def run_business_analysis(operation, payload, *, model):
    from ..assistant_business import run_business_analysis as execute
    return execute(operation, payload, model=model)


def review_payload(context, batch, route):
    # One group belongs to one batch; avoid repeating every relationship quote
    # twice for every rule. Full association audit stays on each saved finding.
    rules = [{k: v for k, v in (rule or {}).items()
              if k not in {'transaction_scope', '_review_group_id'}}
             for _, rule in batch]
    payload = {**context, "rules": rules, "items": [
        {"id": q.id, "definition": q.proposition, "rule_result": rule, "route": route}
        for (q, _), rule in zip(batch, rules)]}
    if batch and (batch[0][1] or {}).get('transaction_scope'):
        payload['transaction_scope'] = deepcopy(batch[0][1]['transaction_scope'])
    return payload


def review_batch_key(rule):
    definition = (rule or {}).get("source_definition") or {}
    documents = set()
    for subrule in definition.get("sub_rules") or [definition]:
        documents.update(subrule.get("docs") or definition.get("docs") or [])
    for dependency in ((rule or {}).get('rule_settings') or {}).get('dependencies') or []:
        if dependency.get('document_type'):
            documents.add(dependency['document_type'])
    return tuple(sorted(documents))


def review_batches(context, pending, route="deepseek"):
    """One stable plan: payment scope, overlapping materials, at most 12 items.

    A saved full-plan assignment keeps a selected/reused subset in its original
    group, so its actual prompt remains covered by the recorded reuse basis.
    """
    groups = {}
    for pair in pending:
        rule = pair[1] or {}
        scope = (rule.get('transaction_scope') or {}).get('scope_id')
        assignment = rule.get('_review_group_id')
        key = (scope, assignment) if assignment is not None else (scope, review_batch_key(rule))
        groups.setdefault(key, []).append(pair)
    planned = []
    for batch in groups.values():
        scope = ((batch[0][1] or {}).get('transaction_scope') or {}).get('scope_id')
        types = set().union(*(set(review_batch_key(rule)) for _, rule in batch))
        candidates = []
        if (batch[0][1] or {}).get('_review_group_id') is None:
            for index, (other_scope, other_types, other_batch) in enumerate(planned):
                if other_scope != scope or (other_batch[0][1] or {}).get('_review_group_id') is not None:
                    continue
                union = types | other_types
                overlap = len(types & other_types)
                if (not union) or (overlap and 2 * overlap >= len(union)):
                    candidates.append((overlap / len(union) if union else 1, -index, index))
        if candidates:
            index = max(candidates)[2]
            planned[index][1].update(types)
            planned[index][2].extend(batch)
        else:
            planned.append((scope, types, batch))
    positions = {q.id: index for index, (q, _) in enumerate(pending)}
    planned.sort(key=lambda group: min(positions[q.id] for q, _ in group[2]))
    for _, _, members in planned:
        members = sorted(members, key=lambda pair: positions[pair[0].id])
        for start in range(0, len(members), 12):
            batch = members[start:start + 12]
            yield batch, review_payload(context, batch, route)


def _normalise_quote(value):
    from ..parsing.records import ocr_quote_text
    # Reuse the parser's comparison view, including NUL cell boundaries and
    # literal deletion/unknown/checkbox markers. Stored quotations stay intact.
    visible = ocr_quote_text(unescape(value))
    return " ".join(unicodedata.normalize("NFKC", visible).casefold().split())


def _source_spans(document):
    """Collect OCR/source excerpts with an explicit original-block receipt."""
    spans = []

    def add(value, page, metadata):
        if (isinstance(value, str) and value.strip() and type(page) is int and page > 0
                and isinstance(metadata.get('block_id'), str) and metadata['block_id'].strip()
                and metadata.get('text_origin') != 'model_transcription'):
            spans.append((_normalise_quote(value), page, metadata.get('block_id'), metadata.get('method')))

    def walk_source(value, inherited_page=None, inherited_metadata=None):
        inherited_metadata = inherited_metadata or {}
        if isinstance(value, dict):
            page = value.get("page", inherited_page)
            metadata = {**inherited_metadata, **{key: value[key] for key in
                ('block_id', 'method', 'text_origin') if key in value}}
            for key, item in value.items():
                if key in {"text", "quote", "excerpt", "clause_text"} and isinstance(item, str):
                    add(item, page, metadata)
                else:
                    walk_source(item, page, metadata)
        elif isinstance(value, list):
            for item in value:
                walk_source(item, inherited_page, inherited_metadata)

    walk_source({"sources": document.get("sources") or {},
                 "source_context": document.get("source_context") or {}})
    # Parsing records retain OCR blocks alongside normalized values. Read only
    # their explicit block evidence; never let values, AI quotes or transcriptions
    # elsewhere in machine_fields prove a quotation.
    def walk_ocr_sources(value):
        if isinstance(value, dict):
            if 'text' in value and 'block_id' in value:
                add(value.get('text'), value.get('page'), value)
            for key, child in value.items():
                if key not in {'value', 'raw_value', 'normalized_value', 'effective_value',
                               'suggested_value', 'reason', 'reminder', 'evidence_refs'}:
                    walk_ocr_sources(child)
        elif isinstance(value, list):
            for child in value:
                walk_ocr_sources(child)

    walk_ocr_sources(document.get('machine_fields') or {})
    return [(text, page, block_id, method) for text, page, block_id, method in spans if text]


def _is_visual_observation_ref(ref):
    return (ref.get('source_kind') == 'model_visual_observation'
            or ref.get('text_origin') == 'model_transcription'
            or ref.get('method') == 'vision_image')


def _original_quote_location(document, quote, page, ref):
    from ..parsing.source_geometry import locate_quote, page_sources
    sha = document.get('source_sha256')
    context = document.get('source_context') or {}
    nested = ref.get('source') if isinstance(ref.get('source'), dict) else {}
    selector = {**nested, **ref}
    if (not isinstance(sha, str) or re.fullmatch(r'[0-9a-fA-F]{64}', sha) is None
            or context.get('source_sha256') != sha or not document.get('pdf_file')
            or context.get('source_issue') == 'ORIGINAL_SOURCE_MISMATCH'
            or any(selector.get(key, document.get(key)) != document.get(key)
                   for key in ('source_sha256', 'doc_id', 'doc_code', 'pdf_file'))):
        return None
    sources = page_sources(context.get('pages'), document)
    # An explicitly cited field may select its already-bound original cell.
    # The selected source is only an occurrence selector: its box is never
    # trusted, and the literal quote is rechecked against this frozen original.
    field_key = selector.get('field_key') or selector.get('field')
    if (isinstance(field_key, str) and selector.get('cell_id') is None
            and selector.get('text_range') is None):
        field_sources = document.get('sources')
        selected = field_sources.get(field_key) if isinstance(field_sources, dict) else None
        if (isinstance(selected, dict) and selected.get('source_sha256') == sha
                and selected.get('page') == page
                and selected.get('text_origin') != 'model_transcription'
                and selected.get('method') != 'vision_image'
                and all(selected.get(key, document.get(key)) == document.get(key)
                        for key in ('doc_id', 'doc_code', 'pdf_file'))):
            keys = ('block_id', 'element_id', 'cell_id', 'text_range')
            if any(selected.get(key) is not None for key in keys):
                if any(selector.get(key) is not None and selected.get(key) is not None
                       and selector[key] != selected[key] for key in keys):
                    return None
                selector = {**selector, **{key: selected[key] for key in keys
                            if selector.get(key) is None and selected.get(key) is not None}}
    location = locate_quote(sources, quote, page, selector)
    return {**location, 'source_sha256': sha} if location else None


def _original_quote_bbox(document, quote, page):
    """Recover geometry only from original blocks in this detached run input."""
    from ..parsing.original_text_context import SOURCE_METHODS

    sha = document.get('source_sha256')
    context = document.get('source_context') or {}
    from ..parsing.source_geometry import page_sources
    # Fine receipts own occurrence selection; never replace an ambiguous cell
    # match with the enclosing table rectangle. Legacy caches keep their path.
    if any(row.get('page') == page and row.get('source_geometry')
           for row in page_sources(context.get('pages'))):
        return None
    if (not isinstance(sha, str) or re.fullmatch(r'[0-9a-fA-F]{64}', sha) is None
            or context.get('source_sha256') != sha or not document.get('pdf_file')
            or context.get('source_issue') == 'ORIGINAL_SOURCE_MISMATCH'):
        return None
    # Whole-page original text disambiguates repeated words/amounts. A field's
    # working value or its model evidence_refs cannot establish this identity.
    pages = [row for row in context.get('pages') or []
             if isinstance(row, dict) and row.get('page') == page
             and row.get('method') in SOURCE_METHODS
             and row.get('source_sha256', sha) == sha
             and row.get('text_origin') != 'model_transcription'
             and isinstance(row.get('text'), str)]
    if (not pages or any(_normalise_quote(row['text']).count(quote) != 1 for row in pages)):
        return None
    boxes = set()

    def walk(value, identity=None):
        if isinstance(value, dict):
            identity = {**(identity or {}), **{key: value[key] for key in
                        ('source_sha256', 'doc_id', 'doc_code', 'pdf_file') if key in value}}
            text, box = value.get('text'), value.get('bbox')
            if (isinstance(text, str) and quote in _normalise_quote(text)
                    and type(value.get('page')) is int and value['page'] == page
                    and isinstance(value.get('block_id'), str) and value['block_id'].strip()
                    and value.get('method') in SOURCE_METHODS
                    and value.get('text_origin') != 'model_transcription'
                    and all(identity.get(key, document.get(key)) == document.get(key)
                            for key in ('source_sha256', 'doc_id', 'doc_code', 'pdf_file'))
                    and isinstance(box, (list, tuple)) and len(box) == 4
                    and all(type(v) in (int, float) and math.isfinite(v) for v in box)
                    and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
                boxes.add((value['block_id'], tuple(box)))
            for key, child in value.items():
                if key not in {'value', 'raw_value', 'normalized_value', 'effective_value',
                               'suggested_value', 'reason', 'reminder', 'evidence_refs', 'source'}:
                    walk(child, identity)
        elif isinstance(value, list):
            for child in value:
                walk(child, identity)

    # These are original parser block receipts, not doc.field_sources or the
    # model's supplied locator. Duplicate copies of the same block are harmless.
    walk(document.get('machine_fields') or {})
    walk(context.get('pages') or [])
    return list(next(iter(boxes))[1]) if len(boxes) == 1 else None


def _visual_observation_records(ref, document):
    """Match authorized observation provenance, not an independent image check."""
    context = (document or {}).get('source_context') or {}
    quote = ref.get('text') or ref.get('quote')
    return [deepcopy(record) for record in context.get('visual_observations') or []
        if isinstance(record, dict) and isinstance(quote, str) and quote.strip()
        and record.get('text') == quote and type(ref.get('page')) is int
        and record.get('page') == ref['page']
        and record.get('source_sha256') == context.get('source_sha256')
        and isinstance(record.get('source_sha256'), str) and len(record['source_sha256']) == 64
        and isinstance(record.get('image_sha256'), str) and len(record['image_sha256']) == 64
        and record.get('method') == 'vision_image'
        and record.get('text_origin') == 'model_transcription']


def _annotate_evidence_refs(refs, documents, external_sources=None):
    """Keep each model quotation and attach its source verification for display."""
    if not isinstance(refs, list):
        return []
    by_code = {doc.get('doc_code'): doc for doc in documents if isinstance(doc, dict)}
    annotated = []
    for ref in refs:
        if isinstance(ref, dict):
            item = deepcopy(ref)
            # Model metadata is a report, never an original-file locator. Keep
            # it as audit text so recursive evidence readers cannot adopt it.
            locator_keys = ('source', 'pdf_file', 'doc_id', 'source_sha256', 'bbox',
                            'source_url', 'reader_url', 'url', 'link', 'retrieval_source',
                            'block_id', 'element_id', 'cell_id', 'text_range', 'precision')
            reported = {key: ref[key] for key in locator_keys if key in ref}
            item.pop('reported_locator_json', None)
            if reported:
                item['reported_locator_json'] = json.dumps(reported, ensure_ascii=False, default=str)
            for key in locator_keys:
                item.pop(key, None)
            external = 'external_source_ref' in ref
            document = by_code.get(ref.get('doc_code')) if not external else None
            # This mapping comes from the detached inputs of THIS run. An empty
            # source deliberately supplies no identity for a latest-file fallback.
            source = {}
            if document:
                for key in ('doc_code', 'doc_id', 'pdf_file', 'source_sha256', 'type_code'):
                    item.pop(key, None)
                    if document.get(key) is not None:
                        item[key] = deepcopy(document[key])
                if document.get('pdf_file'):
                    source = {key: deepcopy(document[key]) for key in
                              ('doc_code', 'doc_id', 'pdf_file', 'source_sha256', 'type_code')
                              if document.get(key) is not None}
            item['source'] = source
            receipt = (external_sources or {}).get(ref.get('external_source_ref')) if external else None
            if isinstance(receipt, dict):
                for key in ('source_url', 'reader_url'):
                    if receipt.get(key):
                        item[key] = receipt[key]
                for key in ('url', 'link'):
                    if ref.get(key) and ref[key] in (receipt.get('source_url'), receipt.get('reader_url')):
                        item[key] = ref[key]
            if _is_visual_observation_ref(ref) and not external:
                # Match an authorized model record, never promote its short text
                # to an original OCR quotation or an independent visual check.
                records = _visual_observation_records(ref, by_code.get(ref.get('doc_code')))
                # Claimed hashes/labels/geometry are not source receipts. All
                # actual identity and ambiguous same-text labels stay in records.
                for key in ('image_sha256', 'block_id',
                            'block_ids', 'method', 'label', 'visual_state'):
                    item.pop(key, None)
                item['verification_status'] = 'verified' if records else 'unverified'
                item['verification_scope'] = 'model_observation_record'
                item['source_kind'] = 'model_visual_observation' if records else 'unverified_reference'
                item['text_origin'] = 'model_transcription'
                item['visual_observation_records'] = records
                item['verification_note'] = (
                    '已匹配获准模型视觉观察记录；仅确认同页同文记录存在，不代表具体栏位圈选事实或原件已获独立核实'
                    if records else '未核实：未匹配获准模型视觉观察记录；不以同文OCR匹配代替视觉来源核实')
                item['bbox'] = None
                if records:
                    item['page'] = records[0]['page']
                    source['page'] = records[0]['page']
                else:
                    item.pop('page', None)
                annotated.append(item)
                continue
            supported = _evidence_refs_supported([ref], documents, external_sources)
            item['verification_status'] = 'verified' if supported else 'unverified'
            item['source_kind'] = ('external_excerpt' if external else 'original_ocr_quote') if supported else 'unverified_reference'
            if supported and external:
                item['verification_note'] = '已匹配获准外部来源回执摘录（仅核实摘录来源，不代表业务结论已核实）'
            elif supported:
                quote = _normalise_quote(ref.get('text') or ref.get('quote'))
                matches = [(page, method) for text, page, _, method in _source_spans(document)
                           if quote in text and (ref.get('page') is None or page == ref.get('page'))]
                pages = {page for page, _ in matches}
                if len(pages) == 1:
                    item['page'] = source['page'] = next(iter(pages))
                    location = _original_quote_location(document, quote, item['page'], ref)
                    # Model claims are only selectors; project server receipts.
                    for key in ('block_id', 'element_id', 'cell_id', 'text_range', 'precision'):
                        item.pop(key, None)
                    bbox = location.get('bbox') if location else _original_quote_bbox(document, quote, item['page'])
                    if location:
                        item.update(deepcopy(location)); source.update(deepcopy(location))
                    if bbox is not None:
                        item['bbox'] = source['bbox'] = bbox
                native = all(method in {'pdf_text', 'native_text'} for _, method in matches)
                item['source_kind'] = 'original_native_quote' if native else 'original_ocr_quote'
                item['verification_note'] = ('已匹配原件 PDF 文字层引文' if native else '已匹配原件 OCR 引文') + '（仅核实文字来源，不代表业务结论已核实）'
            else:
                doc = by_code.get(ref.get('doc_code'))
                candidates = _source_spans(doc) if doc else []
                quote = ref.get('text') or ref.get('quote')
                normalized = _normalise_quote(quote) if isinstance(quote, str) else ''
                page = ref.get('page')
                same_page = any(page is None or span_page == page for _, span_page, _, _ in candidates)
                note = '未核实：缺少可匹配的原件逐字引文'
                if candidates and not same_page:
                    note = '未核实：引用页码与可用原件引文不匹配'
                if 'external_source_ref' in ref:
                    note = '未核实：缺少可匹配的外部来源摘录回执'
                item['verification_note'] = note + '；保留原引文供初审参考，不据此定位原文'
                # A page/box from an unsupported quotation is not a locator.
                item.pop('page', None)
                item.pop('bbox', None)
            annotated.append(item)
        else:
            annotated.append({'text': str(ref), 'verification_status': 'unknown',
                'source_kind': 'unknown', 'verification_note':
                    '来源状态未知：旧记录没有可核验的原件引用信息；保留原文供初审参考，不据此定位'})
    return annotated


def _external_quote_matches(quote, excerpt):
    quote, excerpt = unescape(quote), unescape(excerpt)
    if quote in excerpt:
        return True
    compact_quote = ''.join(quote.split())
    paragraphs = re.split(r'\n[ \t]*\n', excerpt.replace('\r\n', '\n'))
    return any(compact_quote in ''.join(paragraph.split()) for paragraph in paragraphs)


def _external_ref_supported(ref, sources):
    source_id = ref.get("external_source_ref")
    source = sources.get(source_id) if isinstance(source_id, str) else None
    if not isinstance(source, dict):
        return False
    quote = ref.get("text") or ref.get("quote")
    page = ref.get("page")
    if (not isinstance(quote, str) or not quote.strip() or not _external_quote_matches(quote, source["excerpt"])
            or "page" not in ref or type(page) is not type(source["page"]) or page != source["page"]
            or ref.get("doc_code") is not None or ref.get("bbox") is not None
            or ("is_full_text" in ref and ref["is_full_text"] is not False)
            or ref.get("content_scope") not in (None, "excerpt")):
        return False
    for key in ("document_id", "document", "source_url", "reader_url"):
        if key in ref and ref[key] != source.get(key):
            return False
    for key in ("url", "link"):
        if key in ref and (not ref[key] or ref[key] not in (source.get("source_url"), source.get("reader_url"))):
            return False
    return True


def _rule_external_sources(rule, lookup_sources):
    """Add only the already loaded excerpts belonging to the current rule."""
    sources = dict(lookup_sources or {})
    for dependency in (rule or {}).get("data_dependency_sources", []):
        for passage in dependency["passages"]:
            if source_ref := passage.get("external_source_ref"):
                sources[source_ref] = {
                    "excerpt": passage["text"], "page": passage["page"],
                    "document_id": dependency["document_id"], "document": dependency["title"],
                    "source_url": passage.get("source_url"), "reader_url": passage.get("reader_url"),
                }
    return sources


def _evidence_refs_supported(refs, documents, external_sources=None):
    if not isinstance(refs, list) or not refs:
        return False
    by_code = {doc.get("doc_code"): doc for doc in documents if isinstance(doc, dict)}
    for ref in refs:
        if not isinstance(ref, dict):
            return False
        if "external_source_ref" in ref:
            if not _external_ref_supported(ref, external_sources or {}):
                return False
            continue
        doc_code = ref.get("doc_code")
        document = by_code.get(doc_code)
        quote = ref.get("text") or ref.get("quote")
        page = ref.get("page")
        if (document is None or not isinstance(quote, str) or not quote.strip() or
                (page is not None and (type(page) is not int or page < 1))):
            return False
        field_key = ref.get("field_key") or ref.get("field")
        if field_key is not None and field_key not in (document.get("fields") or {}):
            return False
        if _is_visual_observation_ref(ref):
            if not _visual_observation_records(ref, document):
                return False
            continue
        quote = _normalise_quote(quote)
        if not quote.replace('\0', '').strip():
            return False
        if not any(quote in source and (page is None or source_page == page)
                   for source, source_page, _, _ in _source_spans(document)):
            return False
    return True


def _group_result_issue(item, rule_result, documents, external_sources=None):
    """Separate incomplete output, contradictory status and unmatched citations."""
    definition = rule_result.get("source_definition") if isinstance(rule_result, dict) else None
    subrules = definition.get("sub_rules") if isinstance(definition, dict) else None
    if not isinstance(subrules, list) or not subrules:
        return None
    results = item.get("subrule_results")
    # A versioned numbered item already is this one subrule. Its validated
    # top-level answer need not repeat itself in an otherwise empty array.
    # An actual nested answer, a different identity or any multi-subrule group
    # still follows the complete coverage/consistency/evidence checks below.
    rule_id = rule_result.get('rule_id')
    numbered = re.fullmatch(r'R\d+S(\d+)', rule_id) if isinstance(rule_id, str) else None
    if (results == [] and len(subrules) == 1 and numbered
            and definition.get('id') == rule_id and item.get('id') == rule_id
            and isinstance(subrules[0], dict) and type(subrules[0].get('seq')) is int
            and subrules[0]['seq'] == int(numbered.group(1))):
        return None
    if not isinstance(results, list) or len(results) != len(subrules):
        return "incomplete_group_result"
    expected = {sub.get("seq") for sub in subrules if isinstance(sub, dict)}
    actual = set()
    statuses = []
    unsupported_evidence = False
    for result in results:
        if not isinstance(result, dict) or type(result.get("seq")) is not int or result["seq"] in actual:
            return "incomplete_group_result"
        if result["seq"] not in expected or result.get("status") not in {"pass", "fail", "needs_review", "not_applicable"}:
            return "incomplete_group_result"
        if not isinstance(result.get("reason"), str) or not result["reason"].strip():
            return "incomplete_group_result"
        if result.get('evidence_refs') and not _evidence_refs_supported(
                result.get("evidence_refs"), documents, external_sources):
            unsupported_evidence = True
        actual.add(result["seq"])
        statuses.append(result["status"])
    if actual != expected:
        return "incomplete_group_result"
    group_status = item.get("status")
    if group_status == "pass" and any(status in {"fail", "needs_review"} for status in statuses):
        return "inconsistent_group_result"
    if group_status == "fail" and "fail" not in statuses:
        return "inconsistent_group_result"
    if group_status == "not_applicable" and any(status != "not_applicable" for status in statuses):
        return "inconsistent_group_result"
    return "unsupported_subrule_evidence" if unsupported_evidence else None


def _consistent_group_result(item, rule_result, documents, external_sources=None):
    return _group_result_issue(item, rule_result, documents, external_sources) is None


def decide(state: str, questions: list[Question], client: C1Client) -> dict:
    if not state.strip() or not questions or len({q.id for q in questions}) != len(questions):
        raise ValueError("C1 requires nonempty state and unique questions")
    digest = hashlib.sha256(json.dumps([state, [(q.id, q.proposition) for q in questions]],
        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    try:
        context = json.loads(state)
        context = context if isinstance(context, dict) else {"context": context}
    except (ValueError, TypeError):
        context = {"context": state}
    rows = {q.id: {"value": None, "status": "needs_review", "stage": "sdk",
        "route": "deepseek" if client.review_model == "deepseek-v4.1-flash" else "selected_model",
        "model": client.review_model, "confidence": None,
        "reason": "", "reminder": [], "evidence_refs": [], "trace": [],
        "risk_level": None, "risk_reason": None, "related_fields": []} for q in questions}
    definitions = {r.get("rule_id"): r for r in context.get("rules", [])}

    def execute(review_questions, payload, model):
        start = time.perf_counter()
        started_at = time.time()
        authorized_documents = client.authorized_documents
        if authorized_documents is None:
            # Direct/legacy callers retain their existing inline document contract.
            sdk_context = payload
        else:
            # The full case crosses the HTTP boundary exactly once. The runtime
            # reconstructs only the listed first-prompt documents from that grant.
            sdk_context = {key: value for key, value in payload.items()
                           if key not in {"documents", "visible_document_codes"}}
            sdk_context["visible_document_codes"] = payload.get("visible_document_codes", [
                doc["doc_code"] for doc in payload.get("documents", [])])
            sdk_context["authorized_evidence"] = {"documents": authorized_documents}
        evidence_documents = authorized_documents if authorized_documents is not None else payload.get("documents", [])
        from ..parsing.source_geometry import without_character_geometry
        sdk_context = without_character_geometry(sdk_context)
        try:
            result = run_business_analysis("rule_review", sdk_context, model=model)
        except Exception as exc:
            result = {"items": [], "model_trace": [], "error": "sdk_" + type(exc).__name__}
        if not isinstance(result, dict):
            result = {"items": [], "error": "invalid_sdk_response"}
        if any(name in result and result[name] != sdk_context.get(name) for name in ("task_id", "task_version")):
            raise ReviewInputMismatch('SDK_IDENTITY_OR_VERSION_MISMATCH')
        sdk_trace = {"model_requested": model, "operation": "rule_review",
            "started_at_unix": started_at, "finished_at_unix": time.time(),
            "seconds": round(time.perf_counter() - start, 6),
            "request_chars": len(json.dumps(sdk_context, ensure_ascii=False, default=str)),
            "error": result.get("error"), "model_trace": result.get("model_trace") or []}
        client.calls.append(sdk_trace)
        returned = {}
        duplicates = set()
        for item in result.get("items") or []:
            if not isinstance(item, dict):
                continue
            key = item.get("id")
            if key in returned:
                duplicates.add(key)
            returned[key] = item
        for q in review_questions:
            row, item = rows[q.id], returned.get(q.id, {})
            status = item.get("status")
            trace = result.get("model_trace") or []
            row["trace"].extend(trace if isinstance(trace, list) else [trace])
            if item.get("error") or q.id in duplicates or status not in {"pass", "fail", "needs_review", "not_applicable"}:
                row.update(reason=result.get("error") or "SDK未返回该ID的有效四态初判", service_error="invalid_sdk_item")
                continue
            confidence = item.get("confidence")
            if confidence is not None and (type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1):
                row.update(reason="SDK confidence类型或范围无效", service_error="invalid_sdk_item")
                continue
            if item.get("reason") is not None and not isinstance(item["reason"], str):
                row.update(reason="SDK reason类型无效", service_error="invalid_sdk_item")
                continue
            risk_level = item.get("risk_level")
            risk_reason = item.get("risk_reason")
            if (risk_level not in (None, "high", "medium", "low") or
                    (risk_reason is not None and not isinstance(risk_reason, str))):
                row.update(reason="SDK风险字段类型或枚举无效", service_error="invalid_sdk_item")
                continue
            reason = item.get("reason")
            refs = item.get("evidence_refs")
            rule_result = definitions.get(q.id)
            if not isinstance(reason, str) or not reason.strip():
                row.update(reason="SDK缺少具体判定依据", service_error="invalid_sdk_item")
                continue
            reminder = item.get("reminder") or []
            if isinstance(reminder, str):
                reminder = [reminder]
            if not isinstance(reminder, list) or any(not isinstance(value, str) for value in reminder):
                row.update(reason="SDK reminder类型无效", service_error="invalid_sdk_item")
                continue
            docs_by_id = {doc.get("doc_id"): doc for doc in evidence_documents
                          if type(doc.get("doc_id")) is int}
            related, seen = [], set()
            for ref in item.get("related_fields") or []:
                if not isinstance(ref, dict) or type(ref.get("doc_id")) is not int or not isinstance(ref.get("field_key"), str):
                    continue
                doc = docs_by_id.get(ref["doc_id"])
                key = ref["field_key"]
                if doc and key in (doc.get("fields") or {}) and (ref["doc_id"], key) not in seen:
                    related.append({"doc_id": ref["doc_id"], "field_key": key})
                    seen.add((ref["doc_id"], key))
            # These are the model's reported risk and actual field references,
            # not a verified verdict. A citation/coverage doubt must not erase
            # them or replace them with the rule's preset risk.
            row.update(risk_level=risk_level, risk_reason=risk_reason, related_fields=related)
            # Optional display grouping never changes a rule verdict. Retain it
            # only for a single AI-identified missing-evidence cause.
            missing_cause = status == 'needs_review' and item.get('review_issue') == 'missing_evidence'
            for name in ('summary_issue_key', 'summary_issue_reason'):
                value = item.get(name)
                row[name] = value.strip() if missing_cause and isinstance(value, str) and value.strip() else None
            # Keep the actual per-subrule analysis even when its overall verdict
            # needs review; evidence doubts must not erase the returned detail.
            if isinstance(item.get("subrule_results"), list):
                row["subrule_results"] = item["subrule_results"]
            issue, gap = None, None
            external_sources = _rule_external_sources(rule_result, result.get("external_sources"))
            top_supported = _evidence_refs_supported(refs, evidence_documents, external_sources)
            group_issue = _group_result_issue(item, rule_result, evidence_documents, external_sources)
            citation_required = bool(refs) or status in {"pass", "fail", "not_applicable"}
            top_issue = 'unsupported_evidence' if citation_required and not top_supported else None
            structural_issue = group_issue in {'incomplete_group_result', 'inconsistent_group_result'}
            issue = group_issue if structural_issue else (top_issue or group_issue)
            gap = ANALYSIS_ISSUE_MESSAGES.get(issue)
            annotated_refs = _annotate_evidence_refs(refs, evidence_documents, external_sources)
            annotated_subrules = deepcopy(item.get('subrule_results') or [])
            for subrule in annotated_subrules:
                if isinstance(subrule, dict):
                    if subrule.get('evidence_refs') and not _evidence_refs_supported(
                            subrule.get('evidence_refs'), evidence_documents, external_sources):
                        issue = issue or 'unsupported_subrule_evidence'
                        gap = ANALYSIS_ISSUE_MESSAGES[issue]
                    subrule['evidence_refs'] = _annotate_evidence_refs(
                        subrule.get('evidence_refs'), evidence_documents, external_sources)
            if issue:
                # Only citation provenance is independent from the model's
                # four-state result. Structural group failures keep the prior
                # technical handling and remain needs_review.
                preserved_status = issue in {'unsupported_evidence', 'unsupported_subrule_evidence'}
                row.update(confidence=confidence, reason=reason, reminder=reminder,
                           review_issue=item.get("review_issue"),
                           evidence_refs=annotated_refs, subrule_results=annotated_subrules,
                           analysis_diagnostics=[{"code": issue, "message": gap}])
                if preserved_status:
                    row.update(status=status, value={"pass": True, "fail": False}.get(status))
                row['trace'].append({'operation': 'rule_review', 'analysis_issue': issue,
                                     'original_result': deepcopy(item)})
                continue
            row.update(status=status, value={"pass": True, "fail": False}.get(status),
                confidence=confidence, reason=reason, reminder=reminder,
                review_issue=item.get("review_issue"), evidence_refs=annotated_refs,
                subrule_results=annotated_subrules)
        return sdk_trace["request_chars"]

    primary = [(q, definitions.get(q.id)) for q in questions]
    request_chars = execute(questions, review_payload(context, primary, rows[questions[0].id]["route"]), client.review_model)
    # No probability threshold, retry loop or missing-material escalation.
    complex_items = [(q, definitions.get(q.id)) for q in questions
        if rows[q.id].get("status") == "needs_review"
        and rows[q.id].get("review_issue") == "complex_reasoning"
        and not rows[q.id].get("service_error")]
    if complex_items and client.allow_escalation and client.review_model == "deepseek-v4.1-flash":
        batch = complex_items
        payload = review_payload(context, batch, 'glm_escalation')
        previous = {q.id: deepcopy(rows[q.id]) for q, _ in batch}
        payload["first_review"] = [{"id": q.id, "status": previous[q.id]["status"],
            "reason": previous[q.id]["reason"], "evidence_refs": previous[q.id]["evidence_refs"]}
            for q, _ in batch]
        payload["review_instruction"] = (
            "只复核这些明确的复杂疑点。first_review是参考，不是事实来源；核对授权原件后独立初判。"
            "不重复审核其余规则，不请求另一轮升级。仍无法结论则needs_review，简短说明剩余疑点。")
        for q, _ in batch:
            rows[q.id] = {**previous[q.id], "route": "glm_escalation", "model": "glm-5.3",
                "review_issue": None, "trace": [*previous[q.id]["trace"],
                    {"operation": "model_escalation", "first_review": deepcopy(previous[q.id])}]}
        try:
            request_chars += execute([q for q, _ in batch], payload, "glm-5.3")
        except ReviewInputMismatch:
            # A mismatched escalation receipt must not erase independent
            # DeepSeek conclusions already accepted from this batch.
            for q, _ in batch:
                rows[q.id].update(service_error="glm_input_mismatch",
                                  reason="复杂疑点复核回执与本轮输入不匹配")
        for q, _ in batch:
            row = rows[q.id]
            if row.get("service_error"):
                rows[q.id] = {**previous[q.id], "trace": row["trace"],
                    "service_error": "glm_review_failed", "escalation_error": row["reason"],
                    "reminder": [*previous[q.id]["reminder"], "复杂疑点复核执行失败，已保留初审结果"]}
    return {"version": VERSION, "input_sha256": digest, "items": rows,
            "sdk_request_chars": request_chars}
