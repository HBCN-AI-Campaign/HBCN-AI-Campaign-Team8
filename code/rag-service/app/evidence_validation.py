"""Bounded descriptors for point-in-time local shared-evidence checks.

No source text, user identity, external-source certification, or model calls.
Window offsets count Unicode code points, as in evidence_context.prepare_windows.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Annotated, Literal

from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator


VALIDATION_PATH = "/api/v1/evidence/validate"
MAX_VALIDATION_BYTES = 32768
SharedScope = Literal["business_rules", "project_design", "law", "all"]
UUIDText = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
SHA256Text = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
CharOffset = Annotated[int, Field(ge=0, le=2_147_483_647)]


def item_content_matches(item: dict, stored_content: str) -> bool:
    """Fence cached text/windows when a source changes without changing its ID."""
    supplied = item.get("content")
    if not isinstance(supplied, str):
        return True  # Existing ID-only callers still receive lifecycle checks.
    parent_digest = hashlib.sha256(stored_content.encode("utf-8")).hexdigest()
    supplied_digest = hashlib.sha256(supplied.encode("utf-8")).hexdigest()
    excerpt = (item.get("metadata") or {}).get("excerpt")
    if excerpt is None:
        return supplied_digest == parent_digest
    if not isinstance(excerpt, dict):
        return False
    start, end = excerpt.get("start_char"), excerpt.get("end_char")
    if (type(start) is not int or type(end) is not int
            or not 0 <= start < end <= len(stored_content)
            or excerpt.get("offset_unit") != "unicode_codepoint"
            or excerpt.get("parent_chars") != len(stored_content)
            or excerpt.get("parent_content_sha256") != parent_digest
            or excerpt.get("parent_chunk_id") != item.get("chunk_id")):
        return False
    return supplied_digest == hashlib.sha256(stored_content[start:end].encode("utf-8")).hexdigest()


class EvidenceWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    parent_content_sha256: SHA256Text
    parent_chars: Annotated[int, Field(ge=1, le=2_147_483_647)]
    start_char: CharOffset
    end_char: CharOffset
    offset_unit: Literal["unicode_codepoint"]

    @model_validator(mode="after")
    def ordered_bounds(self):
        if not self.start_char < self.end_char <= self.parent_chars:
            raise ValueError("窗口须满足 0 <= start_char < end_char <= parent_chars")
        return self


class EvidenceDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    document_id: UUIDText
    chunk_id: UUIDText
    content_sha256: SHA256Text
    window: EvidenceWindow | None = None

    def matches(self, content: str, parent_digest: str) -> bool:
        if self.window is None:
            return self.content_sha256 == parent_digest
        window = self.window
        if window.parent_chars != len(content) or window.parent_content_sha256 != parent_digest:
            return False
        excerpt = content[window.start_char:window.end_char]
        return self.content_sha256 == hashlib.sha256(excerpt.encode("utf-8")).hexdigest()


class EvidenceValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scope: SharedScope
    evidence: list[EvidenceDescriptor] = Field(min_length=1, max_length=20)


class EvidenceValidationResult(BaseModel):
    index: int = Field(ge=0, le=19)
    status: Literal["current", "unavailable_or_changed"]


class EvidenceValidationResponse(BaseModel):
    all_current: bool
    checked_at: datetime
    results: list[EvidenceValidationResult] = Field(min_length=1, max_length=20)


class EvidenceValidationBoundary:
    """Limit actual streamed bytes before JSON parsing; disable response caching.

    Applies only to this new endpoint, including trailing-slash redirects. Does
    not alter the upload budget or authentication of any other endpoint.
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").rstrip("/") != VALIDATION_PATH:
            return await self.app(scope, receive, send)

        async def no_store(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [
                    (key, value) for key, value in message.get("headers", [])
                    if key.lower() != b"cache-control"
                ] + [(b"cache-control", b"no-store")]}
            await send(message)

        if scope.get("method") != "POST":
            return await self.app(scope, receive, no_store)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            piece = message.get("body", b"")
            if len(body) + len(piece) > MAX_VALIDATION_BYTES:
                response = JSONResponse(status_code=413, content={"detail": "证据检查请求超过 32768 字节上限"})
                return await response(scope, receive, no_store)
            body.extend(piece)
            if not message.get("more_body", False):
                break
        replayed = False

        async def bounded_receive():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, bounded_receive, no_store)
