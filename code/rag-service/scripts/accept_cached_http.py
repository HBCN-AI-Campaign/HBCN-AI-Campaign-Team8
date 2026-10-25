"""Real HTTP/production-engine acceptance; only OCR/Embedding use exact caches.

Never use this cache-only launcher for ordinary production queries. Unknown input
fails closed. It creates a NEW rag_acceptance_* schema, never deletes a schema,
and does not touch the business service, shared production schema or runtime.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', required=True, type=Path)
    parser.add_argument('--cache-dir', required=True, type=Path)
    parser.add_argument('--source', required=True, action='append', type=Path)
    parser.add_argument('--schema', required=True)
    parser.add_argument('--port', type=int, default=8127)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--serve', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--keep-running', action='store_true')
    args = parser.parse_args()
    if not re.fullmatch(r'rag_acceptance_[a-z0-9_]{1,38}', args.schema):
        parser.error('only a new rag_acceptance_* schema is allowed')
    if len(args.source) != 2 or not 1024 <= args.port <= 65535:
        parser.error('two authorized PDFs and a nonprivileged port are required')
    return args


def configure(args):
    token = os.environ.get('RAG_ACCEPTANCE_SERVICE_TOKEN')
    if not token:
        raise RuntimeError('private acceptance token is missing')
    load_dotenv(args.env_file, override=True)
    os.environ.update(SERVICE_TOKEN=token, RAG_DATABASE_SCHEMA=args.schema,
        RAG_DATA_DIR=str(args.cache_dir / (args.schema + '-originals')),
        RAG_ENGINE='postgres', RAG_SEARCH_MODE='vector',
        RAG_RERANK_PROVIDER='disabled', PKULAW_MCP_ENABLED='false',
        RAG_WEB_CONTEXT_ENABLED='false', ASSISTANT_RUNTIME_URL='',
        ASSISTANT_RUNTIME_RESOURCE_FILE='', ASSISTANT_RUNTIME_TOKEN='',
        RAG_UI_DOCUMENT_REVIEW_KEY='', RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE='')


def caches(args):
    from run_cached_rds_acceptance import load_cache
    from app.config import settings
    return load_cache(args.cache_dir, args.source, settings.EMBEDDING_MODEL,
                      settings.EMBEDDING_DIMENSIONS)


def serve(args):
    configure(args)
    _, pages, embeddings, _, _ = caches(args)
    import app.postgres_engine as module

    def cached_extract(filename, content, request_id=None):
        digest = hashlib.sha256(content).hexdigest()
        if digest not in pages:
            raise RuntimeError('OCR cache miss; external calls disabled')
        return pages[digest]

    def cached_embeddings(self, texts):
        if any(value not in embeddings for value in texts):
            raise RuntimeError('Embedding cache miss; external calls disabled')
        return [embeddings[value] for value in texts]

    module.extract_pages = cached_extract
    module.BailianEmbeddings.embed_documents = cached_embeddings
    import uvicorn
    uvicorn.run('app.main:app', host='127.0.0.1', port=args.port,
                access_log=False, log_level='warning')


def accept(args):
    os.environ['RAG_ACCEPTANCE_SERVICE_TOKEN'] = secrets.token_urlsafe(32)
    configure(args)
    pdfs, _, _, queries, _ = caches(args)
    from app.database import sql_engine
    from sqlalchemy import text
    with sql_engine().connect() as connection:
        connection.exec_driver_sql('SET TRANSACTION READ ONLY')
        exists = connection.execute(text('SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname=:s)'),
                                    {'s': args.schema}).scalar_one()
    if exists:
        raise RuntimeError('schema already exists; choose a new acceptance schema, do not overwrite')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', args.port))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    log_path = args.output.with_suffix('.service.log')
    child_args = [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], '--serve']
    with log_path.open('w', encoding='utf-8') as log:
        process = subprocess.Popen(child_args, cwd=ROOT, env=os.environ.copy(),
                                   stdout=log, stderr=log)
    success = False
    try:
        import httpx
        from run_cached_rds_acceptance import EXPECTED_TOP_CITATIONS
        base = f'http://127.0.0.1:{args.port}'
        headers = {'Authorization': 'Bearer ' + os.environ['RAG_ACCEPTANCE_SERVICE_TOKEN']}
        with httpx.Client(base_url=base, headers=headers, timeout=30, trust_env=False) as client:
            deadline = time.monotonic() + 90
            while True:
                if process.poll() is not None:
                    raise RuntimeError('service exited; inspect the private local log')
                try:
                    response = client.get('/api/v1/documents')
                    if response.status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError('service startup did not complete')
                time.sleep(.5)
            assert response.json()['documents'] == []
            denied = httpx.post(base + '/api/v1/query', json={'query': next(iter(queries)), 'scope': 'law'}, trust_env=False)
            assert denied.status_code == 401
            documents = []
            ids = {}
            for digest, (path, content) in pdfs.items():
                response = client.post('/api/v1/ingestions', data={'scope': 'law'},
                                       files={'file': (path.name, content, 'application/pdf')})
                assert response.status_code == 202, f'upload HTTP {response.status_code}'
                assert response.json()['created'] is True
                doc = response.json()['document']
                ids[digest] = doc['id']
                end = time.monotonic() + 120
                while doc['state'] not in {'ready', 'failed', 'quarantined', 'quality_review'}:
                    assert time.monotonic() < end, 'ingestion deadline exceeded'
                    time.sleep(.3)
                    response = client.get(f"/api/v1/documents/{doc['id']}")
                    assert response.status_code == 200
                    doc = response.json()
                assert doc['state'] == 'ready', f"ingestion ended in {doc['state']}"
                source = client.get(f"/api/v1/documents/{doc['id']}/source")
                assert source.status_code == 200 and hashlib.sha256(source.content).hexdigest() == digest
                duplicate = client.post('/api/v1/ingestions', data={'scope': 'law'},
                                        files={'file': (path.name, content, 'application/pdf')})
                assert duplicate.status_code == 202 and duplicate.json()['created'] is False
                assert duplicate.json()['document']['id'] == doc['id']
                documents.append({'id': doc['id'], 'sha256': digest, 'state': doc['state'],
                                  'chunks': doc['chunk_count'], 'quality': doc.get('quality', {}).get('review_status')})
            citations = []
            for query in queries:
                response = client.post('/api/v1/query', json={'query': query, 'scope': 'law', 'top_k': 5})
                assert response.status_code == 200, f'query HTTP {response.status_code}'
                items = response.json()['evidence']
                expected_sha, expected_page = EXPECTED_TOP_CITATIONS[hashlib.sha256(query.encode()).hexdigest()[:12]]
                best = items[0]
                assert best['document_id'] == ids[expected_sha] and best['page'] == expected_page
                assert all(item['page'] != 8 for item in items)
                metadata = best['metadata']
                assert metadata['metadata']['quality_warning'] is True
                focus = client.get(metadata['reader_url'])
                assert focus.status_code == 200 and focus.json()['focus']['chunk_id'] == metadata['chunk_id']
                citations.append({'query': query, 'document_name': best['document_name'],
                    'document_id': best['document_id'], 'page': best['page'], 'score': round(best['score'], 4),
                    'chunk_id': metadata['chunk_id'], 'reader_url': metadata['reader_url'], 'quality_warning': True})
            ui = client.get('/ui/')
            assert ui.status_code == 200 and 'text/html' in ui.headers.get('content-type', '')
            result = dict(result='PASS', transport='real loopback HTTP, uvicorn subprocess',
                retrieval='production PostgresEngine / PGVectorStore / HSBC RDS',
                dependencies='exact prior OCR/Embedding caches; misses fail closed',
                schema=args.schema, documents=documents, citations=citations,
                unauthorized_http=401, ui_http=200, ocr_calls=0, embedding_api_calls=0,
                browser_workflow_verified=False, agentic_runtime_verified=False,
                service_url=base, service_pid=process.pid if args.keep_running else None,
                warning='isolated cache-only acceptance service, not a general production deployment')
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps(result, ensure_ascii=True, indent=2))
            success = True
    finally:
        if not (success and args.keep_running):
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == '__main__':
    args = arguments()
    try:
        serve(args) if args.serve else accept(args)
    except Exception as exc:
        # Never echo SQL, resource addresses, credential values or vendor bodies.
        print('FAIL ' + type(exc).__name__ + ': acceptance incomplete; inspect controlled local diagnostics', file=sys.stderr)
        raise SystemExit(1)
