"""Read existing parser candidate/section provenance for C1 reference analysis.

No product aliases, page numbers, benchmark answers or new facts are generated.
Unverified section rows remain usable reference inputs, never approved terms.
"""
import hashlib
import json

from ..parsing.current import current_parsing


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
