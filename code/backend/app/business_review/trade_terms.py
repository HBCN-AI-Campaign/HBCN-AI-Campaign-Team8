"""Independent review of the complete trade terms, bound to one current PDF.

This is the human fallback while the parser lacks a receipt for full clause and
incorporation coverage. OCR confidence on one field is not such a receipt.
Referenced terms must be in this PDF (replace it with a complete version first).
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FIELD = "trade_terms_scope"

class TermsScope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    page_count: int = Field(ge=1, le=10000)
    all_pages_checked: bool
    references: Literal["none", "included", "missing"]
    clauses: str = Field(min_length=1, max_length=3000)


def validate_scope(value, doc):
    scope=TermsScope.model_validate(value)
    if not doc.file_sha256 or scope.file_sha256!=doc.file_sha256 or scope.page_count!=doc.page_count:
        raise ValueError("条款核读记录与当前原件或真实页数不一致")
    if not scope.clauses.strip():raise ValueError("请记录完整的相关条款及所在页码")
    return scope


def require_scope(c, doc):
    from .rules import FactsUnavailable
    # Publish the missing evidence too, so the UI can open the same source PDF.
    if FIELD not in doc.fields:
        from .contracts import Evidence
        c.evidence.append(Evidence(ref=f"{doc.doc_code}.{FIELD}",doc_code=doc.doc_code,
            field=FIELD,value=None,file=next((e.file for e in doc.sources.values() if e.file),None)))
    try:
        value=c.get(doc,FIELD)
        evidence=doc.sources[FIELD]
        if evidence.verification!="reviewer" and not (c.snapshot.allow_gold and evidence.verification=="gold_manual"):
            raise ValueError("局部OCR字段不能自报整份条款齐备")
        if not evidence.quote.strip():raise ValueError("整份条款核读记录缺少原件摘录")
        scope=validate_scope(value,doc)
        if not scope.all_pages_checked or scope.references=="missing":
            raise ValueError("背面或引用条款未齐备、未核读，须先补齐完整原件")
    except (ValueError,TypeError,FactsUnavailable) as exc:
        raise FactsUnavailable(f"{doc.doc_code} 条款范围未核实：{exc}") from None
    return scope


def scope_refs(snapshot, docs):
    from .rules import Check, FactsUnavailable
    c=Check(snapshot)
    try:
        for doc in docs:require_scope(c,doc)
    except (FactsUnavailable,ValueError):return None
    return {e.ref for e in c.evidence}
