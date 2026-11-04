"""百炼 OpenAI 兼容 Embedding 客户端（本地试运行引擎用）。

本地引擎不依赖 RAGFlow：文档切片后用本客户端生成向量，存入本地 SQLite。
"""
from __future__ import annotations

from typing import Any
import asyncio
import logging

import httpx

from .config import settings
from .request_control import check_cancelled, run_async

EMBEDDING_BATCH_SIZE = 20
logger = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    """Embedding 调用失败。"""


class EmbeddingNotConfiguredError(EmbeddingError):
    """BAILIAN_BASE_URL 或 BAILIAN_API_KEY 尚未配置。"""


class EmbeddingClient:
    def __init__(self) -> None:
        self.base_url = settings.BAILIAN_BASE_URL.rstrip("/")
        self.api_key = settings.BAILIAN_API_KEY
        self.model = settings.EMBEDDING_MODEL
        self.timeout = settings.REQUEST_TIMEOUT_SECONDS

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
            try:
                response = run_async(lambda: self._post(batch))
            except (httpx.HTTPError, TimeoutError):
                logger.error("embedding_transport_failed model=%s inputs=%s", self.model, len(batch))
                raise EmbeddingError("Embedding 连接失败或超时") from None
            logger.info("embedding_http model=%s inputs=%s status=%s", self.model, len(batch), response.status_code)
            if response.status_code >= 400:
                logger.error("embedding_http_failed model=%s inputs=%s status=%s", self.model, len(batch), response.status_code)
                raise EmbeddingError(f"Embedding 返回 HTTP {response.status_code}")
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
