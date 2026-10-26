from __future__ import annotations

import math
import hashlib
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_postgres import Column, PGEngine, PGVectorStore
from langchain_postgres.v2.indexes import HNSWIndex
from sqlalchemy import MetaData, Table, and_, or_, inspect, select, text, update, func
from sqlalchemy.dialects.postgresql.base import ischema_names
from pgvector.sqlalchemy import Vector

from .config import settings
from .chunking import chunk_text
from .database import ResourceError, database_url
from .document_store import DocumentConflict, DocumentStore, DocumentWithdrawn, utc_now
from .embedding import EmbeddingClient, EmbeddingError
from .parsing import ParseError, extract_pages
from .lexical_index import TOKENIZER_VERSION, index_chunk, lexical_table, pending_chunks, query_expression
from .document_quality import POLICY_VERSION, approval_matches, assess_pages
from .retrieval_fusion import fuse_channels


SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".xlsx", ".txt", ".md", ".csv", ".json", ".mmd", ".html", ".htm",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp",
}


class BailianEmbeddings(Embeddings):
    def embed_documents(self, texts):
        vectors = EmbeddingClient().embed(texts)
        if any(len(vector) != settings.EMBEDDING_DIMENSIONS or not all(math.isfinite(value) for value in vector) for vector in vectors):
            raise EmbeddingError("Embedding 维度或数值无效，请检查模型配置")
        return vectors

    def embed_query(self, text):
        return self.embed_documents([text])[0]


def quality_predicate(documents):
    report = documents.c.provenance["quality_report"]
    return and_(report["policy_version"].astext == POLICY_VERSION,
        report["status"].astext.in_(["mechanically_checked", "quality_review"]))


class PostgresEngine:
    synchronous_upload_ready = True

    def __init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", settings.RAG_VECTOR_TABLE):
            raise ResourceError("向量表配置无效")
        self.documents = DocumentStore()
        url = database_url()
        query = dict(url.query)
        sslmode = query.pop("sslmode", "require")
        timeout = int(query.pop("connect_timeout", "12"))
        if sslmode == "verify-full":
            import ssl

            ssl_context = ssl.create_default_context()
        else:
            ssl_context = False if sslmode == "disable" else "require"
        self.pg_engine = PGEngine.from_connection_string(
            url.set(drivername="postgresql+asyncpg", query=query),
            connect_args={"ssl": ssl_context, "timeout": timeout, "command_timeout": 60},
            pool_size=3, max_overflow=2, pool_pre_ping=True, hide_parameters=True,
        )
        columns = [Column("document_id", "TEXT", False), Column("scope", "TEXT", False),
                   Column("embedding_model", "TEXT", False), Column("searchable", "BOOLEAN", False)]
        if not inspect(self.documents.engine).has_table(settings.RAG_VECTOR_TABLE, schema=settings.RAG_DATABASE_SCHEMA):
            self.pg_engine.init_vectorstore_table(
                settings.RAG_VECTOR_TABLE, settings.EMBEDDING_DIMENSIONS,
                schema_name=settings.RAG_DATABASE_SCHEMA, metadata_columns=columns,
            )
        self.vectors = PGVectorStore.create_sync(
            engine=self.pg_engine, embedding_service=BailianEmbeddings(),
            table_name=settings.RAG_VECTOR_TABLE, schema_name=settings.RAG_DATABASE_SCHEMA,
            metadata_columns=[column.name for column in columns],
        )
        index_name = f"{settings.RAG_VECTOR_TABLE}_hnsw"
        if index_name not in {item["name"] for item in inspect(self.documents.engine).get_indexes(settings.RAG_VECTOR_TABLE, schema=settings.RAG_DATABASE_SCHEMA)}:
            self.vectors.apply_vector_index(HNSWIndex(name=index_name))
        ischema_names.setdefault("vector", Vector)
        self.chunks = Table(settings.RAG_VECTOR_TABLE, MetaData(), schema=settings.RAG_DATABASE_SCHEMA, autoload_with=self.documents.engine)
        self.lexical = lexical_table(self.chunks)
        if settings.RAG_SEARCH_MODE == "hybrid":
            self._require_lexical_ready()
        self.executor = ThreadPoolExecutor(max_workers=settings.RAG_MAX_CONCURRENT_JOBS, thread_name_prefix="rag-ingest")
        self.slots = threading.BoundedSemaphore(settings.RAG_MAX_CONCURRENT_JOBS * 4)

    def submit(self, *, scope, filename, content, content_type, provenance=None):
        if not self.slots.acquire(blocking=False):
            raise ResourceError("处理队列已满，请稍后重试")
        try:
            row, created = self.documents.create(filename, scope, content, content_type, provenance)
            if not created:
                self.slots.release()
                return self.documents.public(row), False
            self.executor.submit(self._job, row["id"])
            return self.documents.public(row), True
        except Exception:
            self.slots.release()
            raise

    def retry(self, document_id):
        if not self.slots.acquire(blocking=False):
            raise ResourceError("处理队列已满，请稍后重试")
        try:
            with self.documents.engine.begin() as connection:
                row = connection.execute(select(self.documents.table).where(self.documents.table.c.id == document_id).with_for_update()).mappings().first()
                if not row or row["state"] != "failed":
                    raise ResourceError("只能重试处理失败的文档")
                connection.execute(update(self.documents.table).where(self.documents.table.c.id == document_id).values(
                    state="queued", stage="received", error=None, updated_at=utc_now(),
                ))
            self.executor.submit(self._job, document_id)
        except Exception:
            self.slots.release()
            raise
        return self.documents.public(self.documents.get(document_id))

    def _job(self, document_id):
        try:
            self.process(document_id)
        finally:
            self.slots.release()

    def process(self, document_id):
        try:
            row = self.documents.get(document_id)
            self.vectors.delete(filter={"document_id": document_id})
            self.documents.set_stage(document_id, "parsing", "正在提取原文", state="processing", error=None)
            original = self.documents.original_path(document_id).read_bytes()
            if hashlib.sha256(original).hexdigest() != row["sha256"]:
                raise ParseError("原件内容与登记摘要不一致，请核对文件存储")
            cached_report = row["provenance"].get("quality_report", {})
            cached_page_report = assess_pages(row["pages"]) if row["pages"] else None
            cache_matches = bool(cached_page_report and cached_report.get("parsed_sha256") == cached_page_report["parsed_sha256"])
            pages = row["pages"] if cache_matches and not row["provenance"].get("force_reparse") else extract_pages(
                row["name"], original, request_id=document_id,
            )
            report = assess_pages(pages)
            provenance = {key: value for key, value in row["provenance"].items() if key != "force_reparse"}
            provenance["quality_report"] = report
            if report["status"] == "quarantined":
                self.documents.set_stage(document_id, "quarantined", "部分或全部解析单元不可安全索引；原件与解析结果已保留", state="quarantined",
                    pages=pages, provenance=provenance)
                return
            approved = approval_matches(row, report)
            indexed_pages = [page for index, page in enumerate(pages)
                if report["units"][index]["retrieval_action"] != "exclude"]
            if not indexed_pages:
                self.documents.set_stage(document_id, "quality_review", "原件与解析结果已保存，但没有安全可检索的页面", state="quality_review",
                    pages=pages, provenance=provenance)
                return
            self.documents.set_stage(document_id, "splitting", "正在切分可引用片段；质量复核可并行进行", pages=pages, provenance=provenance)
            inputs = []
            for page_index, page in enumerate(pages):
                unit = report["units"][page_index]
                if unit["retrieval_action"] == "exclude":
                    continue
                page_text = page["text"].strip()
                cursor = 0
                for piece in chunk_text(page_text):
                    start_index = page_text.find(piece, cursor)
                    cursor = max(cursor, start_index + len(piece) - settings.CHUNK_OVERLAP)
                    inputs.append(Document(page_content=piece, metadata={
                        **{key: value for key, value in row["provenance"].items() if key not in {"quality_report", "quality_approval", "quality_review", "force_reparse"}},
                        "document_id": document_id, "scope": row["scope"], "filename": row["name"],
                        "embedding_model": settings.EMBEDDING_MODEL, "searchable": False,
                        "page": page["page"], "section": page.get("section"), "start_index": start_index,
                        "quality_warning": report["status"] == "quality_review" and not approved,
                        "quality_review_status": "approved" if approved else "pending" if report["status"] == "quality_review" else "not_required",
                        "quality_reasons": unit["review_reasons"],
                    }))
            chunks = inputs
            if not chunks:
                raise ParseError("没有可索引片段")
            for index, chunk in enumerate(chunks):
                chunk.metadata["chunk_index"] = index
            self.documents.set_stage(document_id, "embedding", "正在调用百炼生成向量")
            chunk_ids = [str(uuid.uuid4()) for _ in chunks]
            self.vectors.add_documents(chunks, ids=chunk_ids)
            self.documents.set_stage(document_id, "indexing", "正在提交检索索引")
            with self.documents.engine.begin() as connection:
                source = connection.execute(select(self.documents.table.c.events, self.documents.table.c.state).where(
                    self.documents.table.c.id == document_id).with_for_update()).one()
                if source.state == "withdrawn":
                    raise DocumentWithdrawn("文档已撤回，不能发布索引")
                events = source.events
                if settings.RAG_SEARCH_MODE == "hybrid":
                    for chunk_id, chunk in zip(chunk_ids, chunks):
                        index_chunk(connection, self.lexical, uuid.UUID(chunk_id), chunk.page_content)
                connection.execute(update(self.chunks).where(self.chunks.c.document_id == document_id).values(searchable=True))
                connection.execute(update(self.documents.table).where(self.documents.table.c.id == document_id).values(
                    state="ready", stage="ready_with_warnings" if report["status"] == "quality_review" and not approved else "ready",
                    chunk_count=len(chunks), updated_at=utc_now(),
                    events=[*events, {"stage": "ready_with_warnings" if report["status"] == "quality_review" and not approved else "ready",
                        "label": "已建立索引，部分页面待原文核验" if report["status"] == "quality_review" and not approved else "已完成，可开始问答",
                        "excluded_pages": [unit["page"] for unit in report["units"] if unit["retrieval_action"] == "exclude"],
                        "at": utc_now().isoformat()}],
                ))
        except DocumentWithdrawn:
            return
        except Exception as exc:
            message = str(exc) if isinstance(exc, ParseError) else "处理失败，请检查解析、向量服务或数据库连接后重试"
            try:
                self.documents.set_stage(document_id, "failed", "处理失败", state="failed", error=message)
            except DocumentWithdrawn:
                pass

    def withdraw(self, document_id, *, expected_sha256, reason):
        row = self.documents.withdraw(document_id, self.chunks, expected_sha256=expected_sha256, reason=reason)
        return self.documents.public(row)

    def review_quality(self, document_id, review, actor):
        row = self.documents.get(document_id)
        if not row:
            raise LookupError("文档不存在")
        resume_indexing = review.decision == "approve" and row["state"] == "quality_review"
        if resume_indexing and not self.slots.acquire(blocking=False):
            raise ResourceError("处理队列已满，请稍后重试")
        try:
            self.documents.review_quality(document_id, review, actor, chunks=self.chunks)
            if resume_indexing:
                self.executor.submit(self._job, document_id)
        except Exception:
            if resume_indexing:
                self.slots.release()
            raise
        return self.documents.public(self.documents.get(document_id))

    def current_evidence(self, items):
        """Recheck cached multi-round evidence before publication.

        This guards locally held candidates, not already delivered responses or
        provider requests already in flight. External sources own their lifecycle.
        """
        return self.current_evidence_with_counts(items)[0]

    def current_evidence_with_counts(self, items):
        """Same recheck, plus why candidates were dropped.

        Callers use the counts to tell "知识库确实没有资料" apart from "有候选但被
        质量门禁隐藏"；后者此前只能得到一句"没有检索到证据"。
        """
        external, keys, parseable = set(), set(), set()
        for index, item in enumerate(items):
            if item.get("document_id", "").startswith("pkulaw:") and item.get("metadata", {}).get("source_type") == "pkulaw":
                external.add(index)
                continue
            try:
                keys.add(uuid.UUID(item["chunk_id"]))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            parseable.add(index)
        valid = set()
        if keys:
            d = self.documents.table
            with self.documents.engine.begin() as connection:
                connection.execute(text("SELECT set_config('statement_timeout', '10000', true)"))
                valid = {(row.document_id, str(row.langchain_id)) for row in connection.execute(
                    select(self.chunks.c.document_id, self.chunks.c.langchain_id).join(d, d.c.id == self.chunks.c.document_id).where(
                        self.chunks.c.langchain_id.in_(keys), self.chunks.c.searchable.is_(True),
                        self.chunks.c.embedding_model == settings.EMBEDDING_MODEL, d.c.state == "ready", quality_predicate(d)))}
        kept, hidden, unverifiable = [], 0, 0
        for index, item in enumerate(items):
            if index in external:
                kept.append(item)
            elif index not in parseable:
                unverifiable += 1
            elif (item.get("document_id"), item.get("chunk_id")) in valid:
                kept.append(item)
            else:
                hidden += 1
        return kept, {"hidden_by_quality_gate": hidden, "unverifiable_candidates": unverifiable}

    def recheck_quality(self, document_id, expected_sha256, actor):
        if not self.slots.acquire(blocking=False):
            raise ResourceError("处理队列已满，请稍后重试")
        try:
            with self.documents.engine.begin() as connection:
                row = connection.execute(select(self.documents.table).where(self.documents.table.c.id == document_id).with_for_update()).mappings().first()
                if not row:
                    raise LookupError("文档不存在")
                actor.require(row["scope"], "reviewer")
                if row["sha256"] != expected_sha256 or row["state"] not in {"ready", "failed", "quarantined", "quality_review", "quality_rejected"}:
                    raise DocumentConflict("文档版本或重检状态不匹配")
                connection.execute(update(self.chunks).where(self.chunks.c.document_id == document_id).values(searchable=False))
                connection.execute(update(self.documents.table).where(self.documents.table.c.id == document_id).values(
                    state="queued", stage="quality_recheck", error=None, updated_at=utc_now(),
                    provenance={**{key: value for key, value in row["provenance"].items()
                                   if key not in {"quality_approval", "quality_review"}},
                        "force_reparse": True},
                    events=[*row["events"], {"stage": "quality_recheck", "label": "授权审核人要求重新解析与检查",
                        "actor": actor.subject, "at": utc_now().isoformat()}]))
            self.executor.submit(self._job, document_id)
        except Exception:
            self.slots.release()
            raise
        return self.documents.public(self.documents.get(document_id))

    def upload(self, *, scope, filename, content, content_type="application/octet-stream"):
        row, created = self.documents.create(filename, scope, content, content_type)
        if created:
            self.process(row["id"])
        if self.documents.get(row["id"])["state"] != "ready":
            raise ResourceError("文档未完成索引，请通过处理状态接口检查或重试")
        return [row["id"]]

    def retrieve(self, *, query, scope, top_k):
        return self.retrieve_with_diagnostics(query=query, scope=scope, top_k=top_k)[0]

    def retrieve_with_diagnostics(self, *, query, scope, top_k):
        """Return ``(results, diagnostics)``; ``retrieve`` keeps its old contract.

        Diagnostics let callers tell "知识库确实没有资料" apart from "有候选但被质量
        门禁隐藏" or "候选相似度不足"；这三种情况此前都只表现为空证据。
        """
        if settings.RAG_SEARCH_MODE == "hybrid":
            self._require_lexical_ready()
        filters = {"embedding_model": settings.EMBEDDING_MODEL, "searchable": True}
        if scope != "all":
            filters["scope"] = scope
        matches = self.vectors.similarity_search_with_score(query, k=top_k, filter=filters)
        results = []
        below_min_score = 0
        for document, distance in matches:
            score = max(0.0, min(1.0, 1.0 - float(distance)))
            if score < settings.RAG_RETRIEVAL_MIN_SCORE:
                below_min_score += 1
                continue
            metadata = document.metadata
            document_id = metadata["document_id"]
            results.append({
                "content": document.page_content, "document_id": document_id,
                "document_keyword": metadata["filename"], "page_num": metadata.get("page"),
                "similarity": score, "chunk_id": str(document.id), "metadata": metadata,
                "source_url": f"/api/v1/documents/{document_id}/source",
                "reader_url": f"/api/v1/documents/{document_id}/content?chunk_id={document.id}",
            })
        if settings.RAG_SEARCH_MODE == "hybrid":
            results = fuse_channels(results, self._lexical_retrieve(query=query, scope=scope, top_k=top_k), top_k=top_k)
        candidates = len(results)
        kept, gate = self.current_evidence_with_counts(results)
        diagnostics = {
            "search_mode": settings.RAG_SEARCH_MODE,
            "raw_matches": len(matches),
            "rejected_by_min_score": below_min_score,
            "candidates_after_fusion": candidates,
            "hidden_by_quality_gate": gate["hidden_by_quality_gate"],
            "unverifiable_candidates": gate["unverifiable_candidates"],
            "returned": len(kept),
        }
        return kept, diagnostics

    def _require_lexical_ready(self):
        inspector = inspect(self.documents.engine)
        if not inspector.has_table(self.lexical.name, schema=self.chunks.schema):
            raise ResourceError("混合检索词法索引尚未创建，请先运行 python -m app.lexical_index --apply")
        if self.chunks.name + "_lex_gin" not in {item["name"] for item in inspector.get_indexes(self.lexical.name, schema=self.chunks.schema)}:
            raise ResourceError("词法 GIN 索引缺失，请修复索引后再启用混合检索")
        with self.documents.engine.connect() as connection:
            missing = connection.execute(pending_chunks(self.chunks, self.lexical).where(
                self.chunks.c.searchable.is_(True), self.chunks.c.embedding_model == settings.EMBEDDING_MODEL,
            ).limit(1)).first()
        if missing:
            raise ResourceError("词法索引存在未回填或分词器版本不一致的片段，请运行词法回填命令")

    def _lexical_retrieve(self, *, query, scope, top_k):
        expression = query_expression(query)
        if expression is None:
            return []
        rank = func.ts_rank_cd(self.lexical.c.terms, expression, 32).label("lexical_rank")
        statement = select(self.chunks, rank).join(self.lexical, self.chunks.c.langchain_id == self.lexical.c.chunk_id).where(
            self.chunks.c.searchable.is_(True), self.chunks.c.embedding_model == settings.EMBEDDING_MODEL,
            self.lexical.c.tokenizer_version == TOKENIZER_VERSION, self.lexical.c.terms.op("@@")(expression),
        )
        if scope != "all":
            statement = statement.where(self.chunks.c.scope == scope)
        statement = statement.order_by(rank.desc(), self.chunks.c.langchain_id).limit(top_k)
        with self.documents.engine.begin() as connection:
            connection.execute(text("SELECT set_config('statement_timeout', '10000', true)"))
            matches = connection.execute(statement).mappings().all()
        results = []
        for row in matches:
            metadata = dict(row["langchain_metadata"] or {})
            document_id, chunk_id = row["document_id"], str(row["langchain_id"])
            results.append({"content": row["content"], "document_id": document_id,
                            "document_keyword": metadata.get("filename", document_id), "page_num": metadata.get("page"),
                            "similarity": float(row["lexical_rank"]), "chunk_id": chunk_id, "metadata": metadata,
                            "source_url": f"/api/v1/documents/{document_id}/source",
                            "reader_url": f"/api/v1/documents/{document_id}/content?chunk_id={chunk_id}"})
        return results

    def content(self, document_id, chunk_id=None):
        row = self.documents.get(document_id)
        if not row or row["state"] == "withdrawn":
            return None
        focus = None
        if chunk_id:
            with self.documents.engine.connect() as connection:
                chunk = connection.execute(select(self.chunks).where(
                    self.chunks.c.document_id == document_id, self.chunks.c.langchain_id == uuid.UUID(chunk_id),
                )).mappings().first()
            if not chunk:
                raise LookupError("片段不属于该文档或不存在")
            focus = {"chunk_id": chunk_id, "text": chunk["content"], **(chunk["langchain_metadata"] or {})}
        return {"document": self.documents.public(row), "pages": row["pages"], "focus": focus}

    def readiness(self):
        with self.documents.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            version = connection.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar_one()
            dimension = connection.execute(text("SELECT format_type(atttypid, atttypmod) FROM pg_attribute WHERE attrelid = CAST(:table_name AS regclass) AND attname='embedding'"), {"table_name": f"{settings.RAG_DATABASE_SCHEMA}.{settings.RAG_VECTOR_TABLE}"}).scalar_one()
            d = self.documents.table
            unverified = connection.execute(select(func.count()).select_from(d).where(d.c.state == "ready",
                d.c.embedding_model == settings.EMBEDDING_MODEL, func.coalesce(quality_predicate(d), False).is_(False))).scalar_one()
        if dimension != f"vector({settings.EMBEDDING_DIMENSIONS})":
            raise ResourceError("现有向量表与模型维度不同，请配置独立的新向量表并重新索引")
        if settings.RAG_SEARCH_MODE == "hybrid":
            self._require_lexical_ready()
        return {"database": "ok", "pgvector": version, "embedding_column": dimension,
                "search_mode": settings.RAG_SEARCH_MODE,
                "quality_policy_version": POLICY_VERSION, "unverified_ready_documents": unverified,
                "lexical_tokenizer": TOKENIZER_VERSION if settings.RAG_SEARCH_MODE == "hybrid" else None}


@lru_cache(maxsize=1)
def get_postgres_engine():
    return PostgresEngine()
