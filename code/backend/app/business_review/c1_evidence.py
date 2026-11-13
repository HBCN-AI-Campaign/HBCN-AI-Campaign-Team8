"""Read existing parser candidate/section provenance for C1 reference analysis.

No product aliases, page numbers, benchmark answers or new facts are generated.
Unverified section rows remain usable reference inputs, never approved terms.
"""
import hashlib
import json

from ..parsing.current import current_parsing


def authorized_source_context(doc):
    """Recover literal pages for an already-authorized document, without writes."""
    from .adapter import document_path, document_page_count
    from ..parsing.cache import ResultCache, file_digest
    from ..parsing.config import get_settings
    from ..parsing.original_text_context import original_text_context

    fields = doc.fields or {}
    receipt = fields.get('_parsing') or {}
    source_sha = receipt.get('source_sha256')
    unavailable = {'coverage': 'unavailable', 'pages': [], 'source_sha256': source_sha,
                   'note': '本单据缺少可核对的原件整页文字；已有字段证据仍可独立使用。'}
    # Ignore arbitrary top-level/client context, including contexts without a receipt.
    if not receipt.get('run_id') or not source_sha:
        return {**unavailable, 'source_issue': 'ORIGINAL_RECEIPT_UNAVAILABLE'}
    try:
        path = document_path(getattr(doc, 'pdf_file', None))
        if path is None or file_digest(path) != source_sha:
            return {**unavailable, 'source_issue': 'ORIGINAL_SOURCE_MISMATCH'}
        count = document_page_count(doc.pdf_file)
        stored = receipt.get('source_context')
        stored_pages = []
        stored_conflicts = []
        context = original_text_context(source_sha, [], count)
        if (isinstance(stored, dict) and stored.get('source_sha256') == source_sha
                and stored.get('source_kind') == 'stored_original_pages'):
            stored_pages = stored.get('pages') or []
            stored_conflicts = stored.get('conflicting_pages') or []
            context = original_text_context(source_sha, stored_pages, count,
                source_cache_sha256=stored.get('source_cache_sha256'),
                unresolved_conflicting_pages=stored_conflicts)
        if context['coverage'] == 'complete':
            return context
        archive = ResultCache(root_dir=get_settings().result_cache_dir or None).load_original_text(source_sha)
        if archive and (count is None or archive.get('page_count') == count):
            # Both sets are server-owned original pages, not field fragments. Preserve
            # their union; conflicting full-page texts stay an explicit source gap.
            context = original_text_context(source_sha, stored_pages + (archive.get('pages') or []), count,
                source_cache_sha256=archive.get('source_cache_sha256'),
                unresolved_conflicting_pages=stored_conflicts)
        if context['coverage'] != 'complete':
            context['source_issue'] = 'ORIGINAL_TEXT_PARTIAL' if context['pages'] else 'ORIGINAL_TEXT_UNAVAILABLE'
        return context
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
