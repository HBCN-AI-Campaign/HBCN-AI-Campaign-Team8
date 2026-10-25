from dataclasses import dataclass, field
from typing import Protocol


class ParseError(RuntimeError):
    """Public message must be a code, never a provider response or secret."""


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
