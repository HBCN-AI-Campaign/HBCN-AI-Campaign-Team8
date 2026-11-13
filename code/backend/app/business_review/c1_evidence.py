"""Read existing parser candidate/section provenance for C1 reference analysis.

No product aliases, page numbers, benchmark answers or new facts are generated.
Unverified section rows remain usable reference inputs, never approved terms.
"""
import hashlib
import json
from copy import deepcopy

from ..parsing.current import current_parsing


def _native_original_pages(path, numbers, source_sha):
    """Read only missing physical pages; never render or invoke OCR."""
    import pdfplumber

    pages, issues = [], []
    try:
        with pdfplumber.open(path) as pdf:
            for number in numbers:
                try:
                    native = pdf.pages[number - 1]
                    words = native.extract_words() or []
                    word_text = ' '.join(word['text'] for word in words)
                    text = native.extract_text() or ''
                    image_area = sum(abs(image['x1'] - image['x0']) *
                        abs(image['bottom'] - image['top']) for image in native.images)
                    # Same source-coverage criteria as parsing.preprocess.prepare.
                    page_issues = []
                    if len(word_text.strip()) < 40:
                        page_issues.append('PDF_TEXT_SPARSE')
                    if image_area > native.width * native.height * 0.45:
                        page_issues.append('PDF_LARGE_IMAGE')
                    if page_issues:
                        issues.append({'page': number, 'codes': page_issues})
                    if text.strip():
                        text_sha = hashlib.sha256(text.encode('utf-8')).hexdigest()
                        pages.append({'page': number, 'text': text, 'method': 'pdf_text',
                            'text_origin': 'native_pdf_text', 'text_sha256': text_sha,
                            'block_id': f'native-page:{source_sha}:p{number}:{text_sha}',
                            'source_id_kind': 'server_native_pdf_page', 'issues': page_issues})
                except Exception as exc:
                    issues.append({'page': number, 'codes': ['PDF_TEXT_EXTRACTION_FAILED'],
                                   'exception_type': type(exc).__name__})
    except Exception as exc:
        issues.append({'codes': ['PDF_TEXT_READ_FAILED'], 'exception_type': type(exc).__name__})
    return pages, issues


def authorized_source_context(doc):
    """Recover literal pages for an already-authorized document, without writes."""
    from .adapter import document_path, document_page_count
    from ..parsing.cache import ResultCache, file_digest
    from ..parsing.config import get_settings
    from ..parsing.original_text_context import original_text_context

    fields = doc.fields or {}
    receipt = fields.get('_parsing') or {}
    source_sha = receipt.get('source_sha256')
    has_receipt = bool(receipt.get('run_id') and source_sha)
    unavailable = {'coverage': 'unavailable', 'pages': [], 'source_sha256': source_sha,
                   'note': '本单据缺少可核对的原件整页文字；已有字段证据仍可独立使用。'}
    try:
        path = document_path(getattr(doc, 'pdf_file', None))
        if path is None:
            return {**unavailable, 'source_issue': 'ORIGINAL_SOURCE_MISMATCH'}
        actual_sha = file_digest(path)
        if source_sha and actual_sha != source_sha:
            return {**unavailable, 'source_issue': 'ORIGINAL_SOURCE_MISMATCH'}
        source_sha = actual_sha
        count = document_page_count(doc.pdf_file)
        def with_visual_observations(context):
            # Only server parsing receipts for this actual original may supply
            # these observations. They never become original-text pages/blocks.
            if not has_receipt:
                return context
            parsing=current_parsing(fields)
            observations=[]
            for item in parsing.get('visual_observations') or receipt.get('visual_observations') or []:
                if (not isinstance(item,dict) or item.get('source_sha256')!=source_sha
                        or item.get('text_origin')!='model_transcription'
                        or item.get('method')!='vision_image' or type(item.get('page')) is not int
                        or item['page']<1 or (count is not None and item['page']>count)
                        or not isinstance(item.get('text'),str) or not item['text'].strip()
                        or not isinstance(item.get('image_sha256'),str) or len(item['image_sha256'])!=64):
                    continue
                observations.append({key:deepcopy(item.get(key)) for key in
                    ('label','text','page','visual_state','reason','source_sha256','image_sha256',
                     'method','source_kind','text_origin')})
                observations[-1].update(block_id=None,bbox=None)
            if observations:
                context['visual_observations']=observations
            return context
        stored = receipt.get('source_context')
        stored_pages = []
        stored_conflicts = []
        context = original_text_context(source_sha, [], count)
        # A client context is not a stored-page receipt. Missing receipts may
        # still read this authorized original freshly under its actual SHA.
        if (has_receipt and isinstance(stored, dict) and stored.get('source_sha256') == source_sha
                and stored.get('source_kind') == 'stored_original_pages'):
            stored_pages = stored.get('pages') or []
            stored_conflicts = stored.get('conflicting_pages') or []
            context = original_text_context(source_sha, stored_pages, count,
                source_cache_sha256=stored.get('source_cache_sha256'),
                unresolved_conflicting_pages=stored_conflicts)
        if context['coverage'] == 'complete':
            return with_visual_observations(context)
        archive = (ResultCache(root_dir=get_settings().result_cache_dir or None).load_original_text(source_sha)
                   if has_receipt else None)
        if archive and (count is None or archive.get('page_count') == count):
            # Both sets are server-owned original pages, not field fragments. Preserve
            # their union; conflicting full-page texts stay an explicit source gap.
            context = original_text_context(source_sha, stored_pages + (archive.get('pages') or []), count,
                source_cache_sha256=archive.get('source_cache_sha256'),
                unresolved_conflicting_pages=stored_conflicts + (archive.get('conflicting_pages') or []))
        if context['coverage'] == 'complete':
            return with_visual_observations(context)
        missing = [page for page in context['missing_pages']
                   if page not in context['conflicting_pages']]
        if missing:
            native_pages, native_issues = _native_original_pages(path, missing, source_sha)
            prior_pages = context['pages']
            context = original_text_context(source_sha, prior_pages + native_pages, count,
                source_cache_sha256=context.get('source_cache_sha256'),
                unresolved_conflicting_pages=context['conflicting_pages'])
            if native_pages:
                context['source_kind'] = 'mixed_original_pages' if prior_pages else 'fresh_native_pdf_pages'
                context['note'] = ('原件逐页文字，页内 method 区分已存文字与本次 PDF 文字层读取；'
                    '不是字段工作值或模型转录，文字来源可核不代表勾选、图像或业务结论已核实。')
            if native_issues:
                context['native_read_issues'] = native_issues
        if context['coverage'] != 'complete':
            context['source_issue'] = 'ORIGINAL_TEXT_PARTIAL' if context['pages'] else 'ORIGINAL_TEXT_UNAVAILABLE'
        return with_visual_observations(context)
    except (OSError, ValueError, TypeError):
        return {**unavailable, 'source_issue': 'ORIGINAL_TEXT_READ_FAILED'}


def candidate_details(machine):
    result, seen = [], set()
    for candidate in machine.get("candidates") or []:
        if not isinstance(candidate, dict) or candidate.get("superseded"):
            continue
        value = candidate.get("normalized_value", candidate.get("value"))
        if value in (None, "", [], {}):
            continue
        detail = {k: candidate.get(k) for k in (
            "normalized_value", "raw_value", "issues", "source", "method", "scope",
            "visual_state", "reason", "evidence")}
        detail["normalized_value"] = value
        if not detail["scope"]:
            pages = sorted({e["page"] for e in candidate.get("evidence") or []
                            if isinstance(e, dict) and type(e.get("page")) is int})
            detail["scope"] = {"pages": pages} if pages else None
        signature = json.dumps(detail, sort_keys=True, ensure_ascii=False)
        if signature not in seen:
            result.append(detail)
            seen.add(signature)
    return result


def facility_scopes(documents):
    """Keep product title, clause and its own sources together, even if disputed."""
    result = []
    for doc in documents:
        kind = getattr(doc.type_code, "value", doc.type_code)
        if kind != "FACILITY_LETTER":
            continue
        parsing = current_parsing(doc.fields or {})
        audit = (parsing.get("fields") or {}).get("facility_terms") or {}
        machine = audit.get("machine") or {}
        for index, row in enumerate(machine.get("row_results") or []):
            if not isinstance(row, dict):
                continue
            cells = row.get("cells") or {}
            # A rejected row may still have source-bound readable cells.
            # Do not copy the row's ungrounded free-form original proposal.
            values, proofs = {}, {}
            for key in ("facility_name", "clause_heading", "clause_text"):
                cell = cells.get(key) or {}
                sources = [s for s in cell.get("sources") or []
                           if isinstance(s, dict) and s.get("text") and type(s.get("page")) is int]
                if not cell.get("value") or not sources:
                    break
                values[key] = cell["value"]
                proofs[key] = {"sources": sources, "issues": cell.get("issues") or []}
            if len(values) != 3 or str(values["clause_heading"]).strip().casefold() not in {"purpose", "utilization"}:
                continue
            pages = sorted({s["page"] for part in proofs.values() for s in part["sources"]})
            identity = [doc.doc_code, values, proofs]
            result.append({"scope_id": hashlib.sha256(json.dumps(identity, sort_keys=True,
                ensure_ascii=False).encode()).hexdigest(), "doc_code": doc.doc_code,
                "pdf_file": getattr(doc, "pdf_file", None), "source_sha256": parsing.get("source_sha256"),
                "field_key": "facility_terms", "row_index": index, **values,
                "scope": {"pages": pages}, "cells": proofs, "issues": row.get("issues") or [],
                "verification_status": "unverified", "usage": "product_scoped_reference"})
    return result
