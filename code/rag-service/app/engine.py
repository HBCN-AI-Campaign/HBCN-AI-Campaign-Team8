"""知识库引擎工厂：按配置在 RAGFlow 与本地引擎之间选择。

- 配置了 RAGFLOW_BASE_URL + RAGFLOW_API_KEY -> 使用 RAGFlowClient（正式检索底座）
- 否则配置了 BAILIAN_BASE_URL + BAILIAN_API_KEY -> 使用 LocalEngine（试运行：
  百炼 Embedding + SQLite 向量库 + OCR 文档解析）

两种引擎暴露相同的 ``retrieve`` / ``upload`` 接口，HTTP 契约不变，便于后续无缝切换。
"""
from __future__ import annotations

from typing import Any

from .config import settings
from .chunking import chunk_text
from .embedding import EmbeddingClient
from .local_store import LocalVectorStore
from .ocr import OCRClient
from .ragflow import RAGFlowClient, RAGFlowError, RAGFlowNotConfiguredError


class LocalEngine:
    """本地引擎：百炼 Embedding + SQLite 向量库 + OCR 文档解析。"""

    def __init__(self) -> None:
        self.embedding = EmbeddingClient()
        self.store = LocalVectorStore()
        self.ocr = OCRClient()

    def retrieve(self, *, query: str, scope: str, top_k: int) -> list[dict[str, Any]]:
        vector = self.embedding.embed_one(query)
        return self.store.query(vector, scope, top_k)

    def upload(
        self,
        *,
        scope: str,
        filename: str,
        content: bytes,
        content_type: str = "application/octet-stream",
    ) -> list[str]:
        del content_type
        extracted = self.ocr.extract(filename, content)
        if extracted["error"]:
            raise RAGFlowError(extracted["error"])
        from .document_quality import assess_pages
        report = assess_pages([{"page": None, "text": extracted["text"], "extraction": {
            "method": extracted.get("method", "ocr_unknown" if extracted.get("via_ocr") else "text_decode"),
            "ocr_blocks": extracted.get("ocr_blocks", []),
        }}])
        if report["status"] == "quarantined" or report["units"][0]["retrieval_action"] == "exclude":
            raise RAGFlowError("解析结果没有可检索文本，已隔离；请核对原件后重试")

        chunks = [
            {
                "content": piece,
                "page": None,
                "metadata": {
                    "source": filename,
                    "knowledge_scope": scope,
                    "via_ocr": bool(extracted.get("via_ocr")),
                    "quality_status": report["status"],
                    "quality_review_status": "pending" if report["status"] == "quality_review" else "not_required",
                    "quality_review_reasons": report["review_reasons"],
                    "source_available": False,
                },
            }
            for piece in chunk_text(extracted["text"])
        ]
        if not chunks:
            raise RAGFlowError("未从文件中提取到可入库的文本")

        vectors = self.embedding.embed([chunk["content"] for chunk in chunks])
        for chunk, vector in zip(chunks, vectors):
            chunk["embedding"] = vector

        document_id = self.store.add_document(filename, scope, chunks, quality_report=report)
        return [document_id]


def engine_kind() -> str:
    if settings.RAG_ENGINE == "postgres":
        return "postgres"
    ragflow_ready = bool(settings.RAGFLOW_BASE_URL and settings.RAGFLOW_API_KEY)
    local_ready = bool(settings.BAILIAN_BASE_URL and settings.BAILIAN_API_KEY)

    if settings.RAG_ENGINE == "ragflow":
        return "ragflow" if ragflow_ready else "none"
    if settings.RAG_ENGINE == "local":
        return "local" if local_ready else "none"
    if ragflow_ready:
        return "ragflow"
    if local_ready:
        return "local"
    return "none"


def get_engine() -> Any:
    """按配置返回可用引擎；都未配置时抛出 RAGFlowNotConfiguredError。"""
    kind = engine_kind()
    if kind == "postgres":
        from .postgres_engine import get_postgres_engine

        return get_postgres_engine()
    if kind == "ragflow":
        return RAGFlowClient()
    if kind == "local":
        return LocalEngine()
    raise RAGFlowNotConfiguredError(
        "RAG 引擎尚未配置：设置 RAGFLOW_BASE_URL/RAGFLOW_API_KEY，或 BAILIAN_BASE_URL/BAILIAN_API_KEY"
    )


def retrieval_diagnostics_supported(engine: Any) -> bool:
    """是否真的提供 ``retrieve_with_diagnostics``。

    按**类**而不是实例查找：unittest 的 ``Mock()`` 对任意属性名都会自动生成
    Mock，用实例查找会把"引擎不支持诊断"误判成支持。
    """
    return callable(getattr(type(engine), "retrieve_with_diagnostics", None))
