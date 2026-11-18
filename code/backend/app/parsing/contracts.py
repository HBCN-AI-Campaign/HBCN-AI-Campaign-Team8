from dataclasses import dataclass, field
from typing import Protocol
import math


class ParseError(RuntimeError):
    """Public message must be a code, never a provider response or secret."""


def validate_field_resolution(item: dict, spec: dict, doc_code: str) -> dict:
    """Technical SDK DTO validation only; no confidence/semantic approval gate."""
    from .normalization import normalize
    if not isinstance(item,dict) or item.get('value_origin')!='ai':
        raise ValueError('INVALID_AI_FIELD_ORIGIN')
    state=item.get('verification_status')
    if state not in {'verified','needs_review','missing','conflict','unreadable'}:
        raise ValueError('INVALID_AI_FIELD_STATE')
    confidence=item.get('confidence')
    if confidence is not None and (isinstance(confidence,bool) or not isinstance(confidence,(float,int)) or
            not math.isfinite(confidence) or not 0<=confidence<=1):
        raise ValueError('INVALID_AI_FIELD_CONFIDENCE')
    if spec['data_type'] in {'money','decimal'} and item.get('value') is not None and not isinstance(item['value'],str):
        raise ValueError('AI_DECIMAL_MUST_BE_STRING')
    data_type=spec['data_type']
    # Existing OCR vocabulary/choice normalizers must not become a semantic
    # approval list for SDK decisions (e.g. valid currencies outside that list).
    if data_type=='date':
        raw=item.get('value')
        if raw is not None and not isinstance(raw,str):
            raise ValueError('INVALID_AI_FIELD_DATE_TYPE')
        raw=raw.strip() if isinstance(raw,str) else raw
        try:
            value=normalize(raw,'date')
        except ValueError:
            # Preserve the SDK's nonempty working value without guessing DMY/MDY
            # or treating a formatting failure as an independently verified date.
            value=raw.strip()
            item={**item,'verification_status':'needs_review'}
            note='日期格式或月日顺序尚未确定；保留AI原值，未转换或核实。'
            reminder=item.get('reminder')
            if isinstance(reminder,list):
                item['reminder']=[*reminder,note]
            elif isinstance(reminder,str):
                item['reminder']=(reminder+'\n'+note).strip()
    elif data_type in {'money','decimal','list','rows'}:
        raw=item.get('value')
        # Accept the SDK's single-key rows envelope as the same DTO shape.
        # Keep row contents and the existing normalizer/validation unchanged.
        if (data_type=='rows' and isinstance(raw,dict) and set(raw)=={'rows'}
                and isinstance(raw['rows'],list)
                and all(isinstance(row,dict) for row in raw['rows'])):
            raw=raw['rows']
        value=normalize(raw,data_type)
    else:
        value=item.get('value')
        if value is not None and not isinstance(value,str):
            raise ValueError('INVALID_AI_FIELD_TEXT_TYPE')
        value=value.strip() or None if value is not None else None
    refs=item.get('evidence_refs')
    if not isinstance(refs,list) or any(not isinstance(ref,dict) for ref in refs):
        raise ValueError('INVALID_AI_FIELD_EVIDENCE')
    for ref in refs:
        if ref.get('doc_code',doc_code)!=doc_code:
            raise ValueError('AI_FIELD_EVIDENCE_WRONG_DOCUMENT')
    if not isinstance(item.get('reason'),str) or not isinstance(item.get('reminder'),(str,list)):
        raise ValueError('INVALID_AI_FIELD_EXPLANATION')
    return {**item,'value':value,'confidence':confidence}


@dataclass
class Block:
    id: str
    text: str
    bbox: list[float] | None
    # OCR confidence is optional: TextIn may omit character details.  ``None``
    # means unknown and must not be treated as a low score.
    score: float | None
    method: str
    bbox_issue: str | None = None
    # Literal TextIn geometry; optional for native/Paddle/older cached blocks.
    source_geometry: dict | None = None


@dataclass
class InlineObject:
    id: str
    type: str
    bbox: list[float]
    parent_block_id: str | None = None
    text_range: list[int] | None = None
    method: str = "textin_sdk"


@dataclass
class Page:
    number: int
    width: int
    height: int
    image: bytes = field(repr=False)
    blocks: list[Block] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    needs_ocr: bool = True
    ocr_provider_attempts: list[dict] = field(default_factory=list)
    inline_objects: list[InlineObject] = field(default_factory=list)
    inline_object_warnings: list[str] = field(default_factory=list)


class OcrProvider(Protocol):
    def analyze(self, page: Page) -> list[Block]: ...


class SemanticProvider(Protocol):
    def extract(self, pages: list[Page], type_code: str, specs: list[dict], *, visual: bool) -> list[dict]: ...
    def transcribe_region(self, page: Page, spec: dict) -> dict: ...
    def extract_records(self, pages: list[Page], spec: dict, *, focus_page: int) -> dict: ...
