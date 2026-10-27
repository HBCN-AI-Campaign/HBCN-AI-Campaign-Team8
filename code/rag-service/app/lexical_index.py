"""Versioned jieba + PostgreSQL FTS index, with an explicit resumable backfill.

No embeddings or source files are changed. The chunk FK makes ordinary vector
deletion remove its lexical derivative in the same database transaction.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import unicodedata
from functools import lru_cache

import jieba
from sqlalchemy import Boolean, Column, ForeignKey, Index, MetaData, String, Table, Text, func, inspect, literal_column, select, text
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID, insert

from .database import ResourceError

TOKENIZER_VERSION = "jieba-0.42.1-search-hmm0-nfkc-casefold-v1"
SIMPLE = literal_column("'pg_catalog.simple'::regconfig")


@lru_cache(maxsize=1)
def tokenizer():
    jieba.setLogLevel(logging.WARNING)
    instance = jieba.Tokenizer()
    instance.initialize()
    return instance


def lexical_tokens(content):
    normalized = unicodedata.normalize("NFKC", content).casefold()
    # Strip tsquery syntax and punctuation, without discarding Chinese tokens.
    return [word for part in tokenizer().cut_for_search(normalized, HMM=False)
            for word in re.findall(r"[^\W_]+", part, re.UNICODE)]


def query_expression(query):
    words = list(dict.fromkeys(lexical_tokens(query)))
    if len(words) > 256:
        raise ResourceError("词法查询超过 256 个词，请缩短或拆分问题")
    # OR recall is deliberately broad; fusion/rerank/coverage handle precision.
    return func.websearch_to_tsquery(SIMPLE, " OR ".join(words)) if words else None


def lexical_table(chunks):
    name = chunks.name + "_lexical"
    key = f"{chunks.schema}.{name}" if chunks.schema else name
    if key in chunks.metadata.tables:
        return chunks.metadata.tables[key]
    table = Table(name, chunks.metadata,
                  Column("chunk_id", UUID(as_uuid=True), ForeignKey(chunks.c.langchain_id, ondelete="CASCADE"), primary_key=True),
                  Column("terms", TSVECTOR, nullable=False),
                  Column("tokenizer_version", String(100), nullable=False), schema=chunks.schema)
    # PostgreSQL truncates identifiers at 63 bytes; the validated source name is <=49.
    Index(chunks.name + "_lex_gin", table.c.terms, postgresql_using="gin")
    return table


def index_chunk(connection, table, chunk_id, content):
    statement = insert(table).values(
        chunk_id=chunk_id, terms=func.to_tsvector(SIMPLE, " ".join(lexical_tokens(content))),
        tokenizer_version=TOKENIZER_VERSION,
    )
    connection.execute(statement.on_conflict_do_update(
        index_elements=[table.c.chunk_id],
        set_={"terms": statement.excluded.terms, "tokenizer_version": TOKENIZER_VERSION},
    ))


def pending_chunks(chunks, table):
    return select(chunks.c.langchain_id, chunks.c.content).select_from(chunks.outerjoin(
        table, chunks.c.langchain_id == table.c.chunk_id,
    )).where((table.c.chunk_id.is_(None)) | (table.c.tokenizer_version != TOKENIZER_VERSION))


def backfill(engine, chunks, *, batch_size=200):
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be 1..1000")
    table = lexical_table(chunks)
    table.create(engine, checkfirst=True)
    for index in table.indexes:
        index.create(engine, checkfirst=True)
    count = 0
    while True:
        with engine.begin() as connection:
            # Lock source rows so concurrent re-ingestion/deletion cannot race the FK.
            rows = connection.execute(pending_chunks(chunks, table).order_by(chunks.c.langchain_id)
                                      .limit(batch_size).with_for_update(of=chunks)).all()
            if not rows:
                return count
            for chunk_id, content in rows:
                index_chunk(connection, table, chunk_id, content)
            count += len(rows)


def existing_chunks(engine, *, schema, table_name):
    """Describe the columns this migration needs, without initializing vectors."""
    if not all(isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,48}", value)
               for value in (schema, table_name)):
        raise ResourceError("schema 或向量表配置无效")
    if not inspect(engine).has_table(table_name, schema=schema):
        raise ResourceError("目标向量表不存在；词法命令不会创建源表，请先核对目标 schema")
    return Table(table_name, MetaData(schema=schema),
                 Column("langchain_id", UUID(as_uuid=True), primary_key=True),
                 Column("content", Text, nullable=False),
                 Column("searchable", Boolean, nullable=False),
                 Column("embedding_model", String, nullable=False))


def lexical_status(engine, chunks, *, embedding_model):
    """Read-only derivative readiness; never claims document/model readiness."""
    table = lexical_table(chunks)
    inspector = inspect(engine)
    exists = inspector.has_table(table.name, schema=chunks.schema)
    gin = exists and any(index["name"] == chunks.name + "_lex_gin"
                         and index.get("dialect_options", {}).get("postgresql_using") == "gin"
                         for index in inspector.get_indexes(table.name, schema=chunks.schema))
    with engine.begin() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        connection.execute(text("SELECT set_config('statement_timeout', '10000', true)"))
        total = connection.execute(select(func.count()).select_from(chunks)).scalar_one()
        active = select(chunks.c.langchain_id).where(chunks.c.searchable.is_(True),
                                                    chunks.c.embedding_model == embedding_model)
        active_count = connection.execute(select(func.count()).select_from(active.subquery())).scalar_one()
        if exists:
            pending = pending_chunks(chunks, table).where(chunks.c.searchable.is_(True),
                                                         chunks.c.embedding_model == embedding_model)
            missing = connection.execute(select(func.count()).select_from(pending.subquery())).scalar_one()
        else:
            missing = active_count
    return {"schema": chunks.schema, "vector_table": chunks.name, "lexical_table": table.name,
            "tokenizer": TOKENIZER_VERSION, "source_chunks": total,
            "searchable_current_model_chunks": active_count, "pending_searchable_chunks": missing,
            "lexical_table_exists": exists, "gin_index_exists": gin,
            "lexical_derivative_ready": bool(exists and gin and missing == 0),
            "scope": "lexical derivative only; not document quality, model or full RAG readiness"}


def main():
    parser = argparse.ArgumentParser(description="Create/backfill lexical derivatives; source vectors are unchanged")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--status", action="store_true", help="Read-only status; no table/index/model initialization")
    action.add_argument("--apply", action="store_true", help="Explicitly allow derivative table/index creation and backfill")
    parser.add_argument("--schema", help="Target existing schema; required for --apply, status defaults to configuration")
    args = parser.parse_args()
    from .config import settings
    from .database import sql_engine
    if args.apply and not args.schema:
        parser.error("--apply requires --schema to explicitly select the target; use --status first")
    schema = args.schema or settings.RAG_DATABASE_SCHEMA
    if not all(re.fullmatch(r"[a-z][a-z0-9_]{0,48}", value) for value in (schema, settings.RAG_VECTOR_TABLE)):
        parser.error("invalid schema or vector table")
    engine = sql_engine()
    chunks = existing_chunks(engine, schema=schema, table_name=settings.RAG_VECTOR_TABLE)
    report = lexical_status(engine, chunks, embedding_model=settings.EMBEDDING_MODEL)
    print(json.dumps({"action": "preflight" if args.apply else "status", **report}), flush=True)
    if args.apply:
        count = backfill(engine, chunks)
        print(json.dumps({"action": "applied", "backfilled_chunks": count,
                          **lexical_status(engine, chunks, embedding_model=settings.EMBEDDING_MODEL)}), flush=True)


if __name__ == "__main__":
    main()
