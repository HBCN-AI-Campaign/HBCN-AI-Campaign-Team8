"""Consume upstream ORM fields without inventing confidence, identities or money."""
from __future__ import annotations

from datetime import date
import hashlib
from pathlib import Path

from .contracts import Evidence, ReviewDocument, Snapshot


def document_path(pdf_file):
    from ..config import UPLOAD_DIR, SAMPLE_PDF_DIR
    if not pdf_file:return None
    # Same allowed roots as the existing uploaded/sample document API.
    if str(pdf_file).startswith("uploads/"):
        root=Path(UPLOAD_DIR).resolve()
        candidate=root.joinpath(*Path(pdf_file).parts[1:]).resolve()
    else:
        root=Path(SAMPLE_PDF_DIR).resolve()
        candidate=(root / pdf_file).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():return None
    return candidate


def document_sha256(pdf_file):
    candidate=document_path(pdf_file)
    return hashlib.sha256(candidate.read_bytes()).hexdigest() if candidate else None


def document_page_count(pdf_file):
    """Read actual PDF metadata; a receipt or a reviewer cannot invent pages."""
    import pdfplumber
    candidate=document_path(pdf_file)
    if not candidate:return None
    try:
        with pdfplumber.open(candidate) as pdf:
            count=len(pdf.pages)
        return count if 0<count<=10000 else None
    except Exception:return None


def snapshot_from_task(task, business_date: date, *, audits=None, parsed=None) -> Snapshot:
    audits=audits or {}
    parsed=parsed or {}
    docs=[]
    for doc in sorted(task.documents,key=lambda d:d.doc_code):
        digest=document_sha256(doc.pdf_file)
        page_count=document_page_count(doc.pdf_file)
        sources={}
        for key,value in (doc.fields or {}).items():
            if key.startswith("_"):continue
            raw=(doc.field_sources or {}).get(key) or {}
            # Gold is never trusted via an HTTP-created task. Reviewer verification
            # requires an audit id written by our correction endpoint.
            verified="unknown"
            audit=audits.get(raw.get("review_audit_id"))
            valid_locator=bool(audit and page_count and type(audit.get("page")) is int
                and 1<=audit["page"]<=page_count and isinstance(audit.get("quote"),str) and audit["quote"].strip())
            if digest and valid_locator and audit.get("file_sha256")==digest and audit.get("doc_code")==doc.doc_code and audit.get("field")==key and audit.get("after")==value and audit.get("pdf_file")==doc.pdf_file:
                raw={"page":audit["page"],"quote":audit["quote"]}
                verified="reviewer"
            else:
                proof=parsed.get((doc.pdf_file,key))
                if proof and proof["value"]==value:
                    raw=proof["source"]
                    verified="ocr"
            try:
                sources[key]=Evidence(ref=f"{doc.doc_code}.{key}",doc_code=doc.doc_code,field=key,
                                      value=value,file=doc.pdf_file,page=raw.get("page",1),
                                      bbox=raw.get("bbox"),quote=raw.get("quote", ""),
                                      confidence=raw.get("confidence"),verification=verified)
            except (ValueError,TypeError):
                # Invalid upstream coordinates/confidence remain unknown, never default to verified.
                sources[key]=Evidence(ref=f"{doc.doc_code}.{key}",doc_code=doc.doc_code,
                                      field=key,value=value,file=doc.pdf_file,verification="unknown")
        kind=doc.type_code.value if hasattr(doc.type_code,"value") else str(doc.type_code)
        docs.append(ReviewDocument(doc_code=doc.doc_code,type_code=kind,file_sha256=digest,
                                  page_count=page_count,
                                  fields={k:v for k,v in (doc.fields or {}).items() if not k.startswith("_")},sources=sources))
    return Snapshot(task_code=task.task_code,business_date=business_date,documents=docs,allow_gold=False)
