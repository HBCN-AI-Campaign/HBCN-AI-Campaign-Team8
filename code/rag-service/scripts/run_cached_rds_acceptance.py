from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv


EXPECTED_SOURCE_HASHES = {
    "c4a12418c4c15953a30049a8e68715dfcdbbe56ae64284b32ba80e251f535924",
    "3b6aad78fd4f5adfa804ba423ce697026dab36c370789794c510ef2f6809ef2d",
}
LOW_CONFIDENCE_SOURCE_HASH = "3b6aad78fd4f5adfa804ba423ce697026dab36c370789794c510ef2f6809ef2d"
EXPECTED_TOP_CITATIONS = {
    "0a18a1bd7c21": ("c4a12418c4c15953a30049a8e68715dfcdbbe56ae64284b32ba80e251f535924", 3),
    "755a417652d2": ("3b6aad78fd4f5adfa804ba423ce697026dab36c370789794c510ef2f6809ef2d", 2),
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_cache(cache_dir: Path, sources: list[Path], expected_model: str, dimensions: int):
    pdfs = {}
    for path in sources:
        content = path.read_bytes()
        digest = sha256(content)
        if digest not in EXPECTED_SOURCE_HASHES or digest in pdfs:
            raise ValueError("source PDF set differs from the two authorized acceptance files")
        pdfs[digest] = (path, content)
    if set(pdfs) != EXPECTED_SOURCE_HASHES:
        raise ValueError("both authorized acceptance PDFs are required")

    ocr_rows = json.loads((cache_dir / "ocr-pages.json").read_text(encoding="utf-8"))
    ocr_by_hash = {row["sha256"]: row["pages"] for row in ocr_rows}
    if set(ocr_by_hash) != EXPECTED_SOURCE_HASHES:
        raise ValueError("cached OCR source hashes do not match the authorized PDFs")

    cached_pages = {}
    db = sqlite3.connect(cache_dir / "rag-isolated.sqlite3")
    db.row_factory = sqlite3.Row
    cache_docs = db.execute("SELECT id, name FROM documents ORDER BY id").fetchall()
    ocr_names = {row["name"]: row for row in ocr_rows}
    if len(cache_docs) != 2 or any(row["name"] not in ocr_names for row in cache_docs):
        db.close()
        raise ValueError("cached document metadata does not match the OCR cache")
    for row in cache_docs:
        ocr = ocr_names[row["name"]]
        digest = ocr["sha256"]
        if digest not in pdfs:
            db.close()
            raise ValueError("cached document name maps to an unexpected source hash")
        pages = ocr["pages"]
        if any(not isinstance(page.get("text"), str) for page in pages):
            db.close()
            raise ValueError("cached OCR contains a non-text page")
        cached_pages[digest] = pages

    from app.chunking import chunk_text

    embeddings = {}
    cached_chunks = db.execute("SELECT document_id, content, page, embedding FROM chunks ORDER BY id").fetchall()
    expected_by_name = {}
    for row in cache_docs:
        pages = ocr_names[row["name"]]["pages"]
        expected_by_name[row["name"]] = Counter(
            (page.get("page"), piece)
            for page in pages if page.get("text", "").strip()
            for piece in chunk_text(page["text"].strip())
        )
    actual_by_name = {row["name"]: Counter() for row in cache_docs}
    id_to_name = {row["id"]: row["name"] for row in cache_docs}
    for row in cached_chunks:
        name = id_to_name.get(row["document_id"])
        if name is None:
            db.close()
            raise ValueError("cached chunk references an unknown document")
        actual_by_name[name][(row["page"], row["content"])] += 1
        vector = json.loads(row["embedding"])
        if len(vector) != dimensions or not all(math.isfinite(value) for value in vector):
            db.close()
            raise ValueError("cached document embedding has invalid dimensions or values")
        previous = embeddings.setdefault(row["content"], vector)
        if previous != vector:
            db.close()
            raise ValueError("duplicate cached chunk text has inconsistent vectors")
    if actual_by_name != expected_by_name:
        db.close()
        raise ValueError("cached chunk text differs from the current chunking policy")

    query_vectors = {}
    query_rows = db.execute("SELECT query_text, embedding, model FROM acceptance_queries ORDER BY id").fetchall()
    if len(query_rows) != 2:
        db.close()
        raise ValueError("exactly two cached acceptance queries are required")
    query_hashes = []
    for row in query_rows:
        if row["model"] != expected_model:
            db.close()
            raise ValueError("cached query vector model differs from the configured embedding model")
        vector = json.loads(row["embedding"])
        if len(vector) != dimensions or not all(math.isfinite(value) for value in vector):
            db.close()
            raise ValueError("cached query embedding has invalid dimensions or values")
        query_vectors[row["query_text"]] = vector
        query_hashes.append(sha256(row["query_text"].encode("utf-8"))[:12])
    if any(query in embeddings and embeddings[query] != vector for query, vector in query_vectors.items()):
        db.close()
        raise ValueError("cached query text collides with a document chunk but has a different vector")
    embeddings.update(query_vectors)
    db.close()
    return pdfs, cached_pages, embeddings, query_vectors, query_hashes


def main() -> int:
    parser = argparse.ArgumentParser(description="Run RAG upload/retrieval acceptance against an isolated PostgreSQL schema using cached OCR and embeddings only.")
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--source", type=Path, action="append", required=True)
    parser.add_argument("--timeout-seconds", type=int, default=300)
    parser.add_argument("--reuse-ready-schema", action="store_true",
                        help="run read-only checks against a schema with exactly these two completed documents")
    args = parser.parse_args()
    if len(args.source) != 2 or not re.fullmatch(r"rag_acceptance_[a-z0-9_]{1,38}", args.schema):
        parser.error("provide exactly two source PDFs and a rag_acceptance_* schema name")
    if not args.env_file.is_file() or not args.cache_dir.is_dir():
        parser.error("env file and cache directory must exist")

    load_dotenv(args.env_file, override=True)
    os.environ.update({
        "RAG_DATABASE_SCHEMA": args.schema,
        "RAG_DATA_DIR": str(args.cache_dir / (args.schema + "-originals")),
        "RAG_ENGINE": "postgres",
        "RAG_SEARCH_MODE": "vector",
        "RAG_RERANK_PROVIDER": "disabled",
        "PKULAW_MCP_ENABLED": "false",
        "RAG_WEB_CONTEXT_ENABLED": "false",
    })
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from sqlalchemy import text
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.database import sql_engine
    from app.document_quality import assess_pages
    import app.postgres_engine as postgres_module
    from app.postgres_engine import get_postgres_engine

    try:
        pdfs, pages_by_hash, vector_cache, query_vectors, query_hashes = load_cache(
            args.cache_dir, args.source, settings.EMBEDDING_MODEL, settings.EMBEDDING_DIMENSIONS,
        )
    except Exception as exc:
        print(f"FAIL cache validation: {exc}", file=sys.stderr)
        return 1

    sql = sql_engine()
    with sql.connect() as connection:
        exists = connection.execute(text("SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname=:schema)"),
                                    {"schema": args.schema}).scalar_one()
    if exists != args.reuse_ready_schema:
        expected = "an existing schema with --reuse-ready-schema" if args.reuse_ready_schema else "a fresh schema"
        print(f"FAIL target must be {expected}; no data was changed", file=sys.stderr)
        return 1

    existing_documents = {}
    if args.reuse_ready_schema:
        with sql.connect() as connection:
            rows = connection.execute(text(
                f"SELECT id,sha256,state,chunk_count,jsonb_array_length(pages),events "
                f"FROM {args.schema}.documents ORDER BY sha256"
            )).all()
        if len(rows) != 2 or {row[1] for row in rows} != EXPECTED_SOURCE_HASHES or any(row[2] != "ready" for row in rows):
            print("FAIL existing schema is not exactly the two completed acceptance documents", file=sys.stderr)
            return 1
        for row in rows:
            if "received" not in {event.get("stage") for event in row[5]}:
                print("FAIL existing acceptance document has no upload event", file=sys.stderr)
                return 1
            existing_documents[row[1]] = {"id": row[0], "chunk_count": row[3], "page_count": row[4]}

    report = assess_pages(pages_by_hash[LOW_CONFIDENCE_SOURCE_HASH])
    if not any(unit.get("page") == 8 and unit["retrieval_action"] == "exclude"
               and "low_ocr_confidence_page_excluded" in unit["review_reasons"] for unit in report["units"]):
        print("FAIL page-8 quality policy did not exclude the known low-confidence OCR page", file=sys.stderr)
        return 1

    def cached_extract(filename, content, request_id=None):
        digest = sha256(content)
        if digest not in pages_by_hash:
            raise RuntimeError("OCR cache miss; external OCR is disabled in this acceptance")
        return pages_by_hash[digest]

    def cached_embed_documents(_self, texts):
        missing = [sha256(value.encode("utf-8"))[:12] for value in texts if value not in vector_cache]
        if missing:
            raise RuntimeError(f"embedding cache miss; external embedding is disabled ({','.join(missing)})")
        return [vector_cache[value] for value in texts]

    postgres_module.extract_pages = cached_extract
    postgres_module.BailianEmbeddings.embed_documents = cached_embed_documents

    from app.main import app

    try:
        service = get_postgres_engine()
        headers = {"Authorization": f"Bearer {settings.SERVICE_TOKEN}"}
        ids_by_hash = {}
        durations = {}
        with TestClient(app) as client:
            capabilities = client.get("/api/v1/capabilities", headers=headers)
            if capabilities.status_code != 200 or not capabilities.json().get("document_ingestion"):
                raise RuntimeError("service capabilities did not enable document ingestion")
            for digest, (path, content) in pdfs.items():
                started = time.perf_counter()
                if args.reuse_ready_schema:
                    document_id = existing_documents[digest]["id"]
                    status_response = client.get(f"/api/v1/documents/{document_id}", headers=headers)
                    if status_response.status_code != 200:
                        raise RuntimeError(f"document status API returned HTTP {status_response.status_code}")
                    document = status_response.json()
                    if document.get("sha256") != digest or document.get("state") != "ready":
                        raise RuntimeError("existing acceptance document changed before read-only verification")
                else:
                    response = client.post("/api/v1/ingestions", headers=headers, data={"scope": "law"},
                                           files={"file": (path.name, content, "application/pdf")})
                    if response.status_code != 202:
                        raise RuntimeError(f"upload API returned HTTP {response.status_code}")
                    document = response.json()["document"]
                    if document["sha256"] != digest or not response.json().get("created"):
                        raise RuntimeError("upload did not create the expected fresh acceptance document")
                    document_id = document["id"]
                ids_by_hash[digest] = document_id
                expected_pages = pages_by_hash[digest]
                report = assess_pages(expected_pages)
                expected_chunks = sum(
                    len(postgres_module.chunk_text(page["text"].strip()))
                    for index, page in enumerate(expected_pages)
                    if page.get("text", "").strip() and report["units"][index]["retrieval_action"] != "exclude"
                )
                if args.reuse_ready_schema and (
                    existing_documents[digest]["chunk_count"] != expected_chunks
                    or existing_documents[digest]["page_count"] != len(expected_pages)
                ):
                    raise RuntimeError("existing document page/chunk counts differ from the fixed cached expectation")
                original = service.documents.original_path(document_id)
                if not original.is_file() or sha256(original.read_bytes()) != digest:
                    raise RuntimeError("stored original was not preserved byte-for-byte")
                deadline = time.monotonic() + args.timeout_seconds
                if not args.reuse_ready_schema:
                    while time.monotonic() < deadline:
                        status_response = client.get(f"/api/v1/documents/{document_id}", headers=headers)
                        if status_response.status_code != 200:
                            raise RuntimeError(f"document status API returned HTTP {status_response.status_code}")
                        document = status_response.json()
                        if document.get("state") in {"ready", "failed", "quarantined"}:
                            break
                        time.sleep(0.25)
                if document.get("state") != "ready":
                    raise RuntimeError(f"ingestion ended in {document.get('state')}: {document.get('error') or document.get('stage')}")
                if document.get("chunk_count") != expected_chunks:
                    raise RuntimeError(f"indexed chunk count {document.get('chunk_count')} != expected {expected_chunks}")
                if document.get("quality", {}).get("review_status") != "pending":
                    raise RuntimeError("OCR pages did not retain the pending source-review warning")
                source = client.get(f"/api/v1/documents/{document_id}/source", headers=headers)
                if source.status_code != 200 or sha256(source.content) != digest:
                    raise RuntimeError("original-file HTTP route did not return the exact uploaded PDF")
                content_response = client.get(f"/api/v1/documents/{document_id}/content", headers=headers)
                if content_response.status_code != 200 or len(content_response.json().get("pages", [])) != len(expected_pages):
                    raise RuntimeError("parsed-page content route did not return all cached OCR pages")
                durations[digest] = round(time.perf_counter() - started, 2)

            queries = list(query_vectors)
            retrieval_results = []
            for query in queries:
                query_hash = sha256(query.encode("utf-8"))[:12]
                expected = EXPECTED_TOP_CITATIONS.get(query_hash)
                if expected is None:
                    raise RuntimeError("cached acceptance query has no fixed citation expectation")
                evidence = service.retrieve(query=query, scope="law", top_k=5)
                expected_id = ids_by_hash[expected[0]]
                if not evidence or evidence[0]["document_id"] != expected_id or evidence[0]["page_num"] != expected[1]:
                    raise RuntimeError("cached natural-language query did not return its expected top citation")
                if any(item["page_num"] == 8 for item in evidence):
                    raise RuntimeError("excluded low-confidence page 8 appeared in retrieval results")
                best = evidence[0]
                if not best.get("document_keyword") or not best.get("source_url") or not best.get("reader_url"):
                    raise RuntimeError("retrieval citation is missing filename, source, or reader link")
                if best.get("metadata", {}).get("quality_warning") is not True:
                    raise RuntimeError("unreviewed OCR citation is missing its quality warning")
                focus = client.get(best["reader_url"], headers=headers)
                if focus.status_code != 200 or focus.json().get("focus", {}).get("chunk_id") != best["chunk_id"]:
                    raise RuntimeError("citation reader link does not resolve to its indexed chunk")
                retrieval_results.append({"query_sha256_prefix": query_hash,
                    "document_sha256": expected[0], "page": expected[1], "top_k": len(evidence),
                    "similarity": round(best["similarity"], 4), "quality_warning": True})

        with sql.connect() as connection:
            counts = [tuple(row) for row in connection.execute(text(
                f"SELECT state,count(*) FROM {args.schema}.documents GROUP BY state ORDER BY state"
            )).all()]
            vector_count = connection.execute(text(f"SELECT count(*) FROM {args.schema}.{settings.RAG_VECTOR_TABLE}")).scalar_one()
            page8_count = connection.execute(text(f"SELECT count(*) FROM {args.schema}.{settings.RAG_VECTOR_TABLE} WHERE langchain_metadata->>'page'='8' AND searchable" )).scalar_one()
        if counts != [("ready", 2)] or page8_count != 0:
            raise RuntimeError("RDS readback state or excluded-page assertion failed")

        print(json.dumps({"result": "PASS", "schema": args.schema, "database": "HSBC RDS PostgreSQL",
            "engine": "pgvector", "documents": counts, "vector_chunks": vector_count,
            "excluded_page_8_chunks": page8_count, "ocr_calls": 0, "embedding_api_calls": 0,
            "embedding_model": settings.EMBEDDING_MODEL, "embedding_dimensions": settings.EMBEDDING_DIMENSIONS,
            "query_hashes": query_hashes, "citations": retrieval_results, "upload_seconds": durations,
            "verification_mode": "read_only_existing_schema" if args.reuse_ready_schema else "fresh_upload",
            "external_calls": "blocked; exact local caches only"}, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"FAIL cached RDS acceptance: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
