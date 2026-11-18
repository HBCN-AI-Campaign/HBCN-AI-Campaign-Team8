"""百炼 OpenAI 兼容 Embedding 客户端（本地试运行引擎用）。

本地引擎不依赖 RAGFlow：文档切片后用本客户端生成向量，存入本地 SQLite。
"""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
import asyncio
import logging
import re
import time

import httpx

from .config import settings
from .embedding_pacing import shared_pacer
from .request_control import check_cancelled, run_async

EMBEDDING_BATCH_SIZE = 20
EMBEDDING_429_MAX_RETRIES = 2
EMBEDDING_429_BACKOFF_SECONDS = 1.0
EMBEDDING_429_MAX_WAIT_SECONDS = 30.0
_SAFE_DIAGNOSTIC_VALUE = re.compile(r"^[A-Za-z0-9_.:/-]{1,100}$")
logger = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    """Embedding 调用失败。"""


class EmbeddingNotConfiguredError(EmbeddingError):
    """BAILIAN_BASE_URL 或 BAILIAN_API_KEY 尚未配置。"""


class EmbeddingRateLimitError(EmbeddingError):
    """Embedding 服务在有限重试后仍返回 HTTP 429。"""


class EmbeddingClient:
    def __init__(self) -> None:
        self.base_url = settings.BAILIAN_BASE_URL.rstrip("/")
        self.api_key = settings.BAILIAN_API_KEY
        self.model = settings.EMBEDDING_MODEL
        self.timeout = settings.REQUEST_TIMEOUT_SECONDS
        budget = settings.EMBEDDING_RATE_LIMIT_TOKENS
        self._pacer = shared_pacer(
            self.base_url, self.model, budget, settings.EMBEDDING_RATE_LIMIT_WINDOW_SECONDS,
            settings.EMBEDDING_RATE_LIMIT_STATE_FILE,
        ) if budget else None

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    def _require_configured(self) -> None:
        if not self.configured:
            raise EmbeddingNotConfiguredError("BAILIAN_BASE_URL 或 BAILIAN_API_KEY 尚未配置")

    def embed(self, texts: list[str]) -> list[list[float]]:
        """批量生成向量，返回与 ``texts`` 同序的向量列表。"""
        self._require_configured()
        if not texts:
            return []
        vectors: list[list[float]] = []
        for offset in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            check_cancelled()
            batch = texts[offset:offset + EMBEDDING_BATCH_SIZE]
            response = self._post_with_rate_limit_retry(batch)
            try:
                data = response.json()
            except ValueError as exc:
                raise EmbeddingError("Embedding 返回了无效 JSON") from exc

            usage = data.get("usage") if isinstance(data, dict) else None
            if isinstance(usage, dict):
                counts = {key: value for key, value in usage.items()
                          if key in {"prompt_tokens", "total_tokens"} and type(value) is int and value >= 0}
                if counts:
                    logger.warning("embedding_usage model=%s inputs=%s tokens=%s", self.model, len(batch), counts)

            try:
                items = sorted(data.get("data") or [], key=lambda entry: entry["index"])
                if [item["index"] for item in items] != list(range(len(batch))):
                    raise ValueError("向量索引不匹配")
                batch_vectors = [[float(value) for value in item["embedding"]] for item in items]
            except (KeyError, ValueError, TypeError, AttributeError):
                raise EmbeddingError("Embedding 响应的向量或索引格式无效") from None
            if len(batch_vectors) != len(batch):
                raise EmbeddingError(
                    f"Embedding 返回数量不符：期望 {len(batch)}，实际 {len(batch_vectors)}"
                )
            vectors.extend(batch_vectors)
        return vectors

    def _post_with_rate_limit_retry(self, batch: list[str]) -> httpx.Response:
        chars = sum(len(value) for value in batch)
        input_bytes = sum(len(value.encode("utf-8")) for value in batch)
        for attempt in range(EMBEDDING_429_MAX_RETRIES + 1):
            check_cancelled()
            if self._pacer is not None:
                # UTF-8 bytes are a conservative proxy for this tokenizer's
                # input cost. Include headroom for each independent input.
                self._pacer.acquire(input_bytes + 8 * len(batch))
            try:
                response = run_async(lambda: self._post(batch))
            except (httpx.HTTPError, TimeoutError):
                logger.error("embedding_transport_failed model=%s inputs=%s chars=%s bytes=%s",
                             self.model, len(batch), chars, input_bytes)
                raise EmbeddingError("Embedding 连接失败或超时") from None

            logger.info("embedding_http model=%s inputs=%s chars=%s bytes=%s status=%s attempt=%s",
                        self.model, len(batch), chars, input_bytes, response.status_code, attempt + 1)
            if response.status_code == 429:
                error_code, error_type, request_id = self._provider_diagnostics(response)
                retry_after = self._retry_after_seconds(response)
                logger.warning(
                    "embedding_rate_limited model=%s inputs=%s chars=%s bytes=%s attempt=%s "
                    "retry_after=%s provider_code=%s provider_type=%s request_id=%s",
                    self.model, len(batch), chars, input_bytes, attempt + 1,
                    retry_after, error_code or "unknown", error_type or "unknown", request_id or "unknown",
                )
                delay = retry_after if retry_after is not None else min(
                    EMBEDDING_429_BACKOFF_SECONDS * (2 ** attempt), EMBEDDING_429_MAX_WAIT_SECONDS,
                )
                if self._pacer is not None:
                    self._pacer.cool_down(delay)
                if attempt < EMBEDDING_429_MAX_RETRIES:
                    if self._pacer is None:
                        time.sleep(delay)
                    continue
                raise EmbeddingRateLimitError(
                    f"Embedding 返回 HTTP 429（provider_code={error_code or 'unknown'}）"
                ) from None

            if response.status_code >= 400:
                error_code, error_type, request_id = self._provider_diagnostics(response)
                logger.error(
                    "embedding_http_failed model=%s inputs=%s chars=%s bytes=%s status=%s "
                    "provider_code=%s provider_type=%s request_id=%s",
                    self.model, len(batch), chars, input_bytes, response.status_code,
                    error_code or "unknown", error_type or "unknown", request_id or "unknown",
                )
                raise EmbeddingError(f"Embedding 返回 HTTP {response.status_code}")
            return response
        raise AssertionError("unreachable")

    @staticmethod
    def _safe_diagnostic(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        value = value.strip()
        return value if _SAFE_DIAGNOSTIC_VALUE.fullmatch(value) else None

    @classmethod
    def _provider_diagnostics(cls, response: httpx.Response) -> tuple[str | None, str | None, str | None]:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        error = payload.get("error") if isinstance(payload, dict) else None
        if not isinstance(error, dict):
            error = payload if isinstance(payload, dict) else {}
        code = cls._safe_diagnostic(error.get("code") or payload.get("code") if isinstance(payload, dict) else None)
        error_type = cls._safe_diagnostic(error.get("type"))
        request_id = None
        for name in ("x-request-id", "x-dashscope-request-id", "request-id"):
            request_id = cls._safe_diagnostic(response.headers.get(name))
            if request_id:
                break
        if not request_id and isinstance(payload, dict):
            request_id = cls._safe_diagnostic(payload.get("request_id") or payload.get("requestId"))
        return code, error_type, request_id

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float | None:
        raw = response.headers.get("retry-after")
        if not raw:
            return None
        try:
            seconds = float(raw)
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(raw)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                return None
        return max(0.0, min(seconds, EMBEDDING_429_MAX_WAIT_SECONDS))

    async def _post(self, batch):
        async with asyncio.timeout(self.timeout):
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                return await client.post(
                    f"{self.base_url}/embeddings", json={"model": self.model, "input": batch},
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )

    def embed_one(self, text: str) -> list[float]:
        vectors = self.embed([text])
        if not vectors:
            raise EmbeddingError("Embedding 未返回向量")
        return vectors[0]
