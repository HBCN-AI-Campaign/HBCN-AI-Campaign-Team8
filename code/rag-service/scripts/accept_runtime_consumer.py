"""One real SDKRuntime run against existing isolated RDS evidence; no ingestion.

OCR is never invoked; query embedding must exactly match the existing cache.
The output is created exclusively before preflight so a repeated command cannot
silently spend another run. This is a consumer-contract check, not /answers or
the full multi-call Agentic graph, browser flow, or legal applicability approval.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime, timezone
from unittest.mock import patch

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--runtime-resource-file', type=Path, required=True)
    parser.add_argument('--runtime-url', default='http://127.0.0.1:8094')
    parser.add_argument('--cache-dir', type=Path, required=True)
    parser.add_argument('--source', type=Path, action='append', required=True)
    parser.add_argument('--schema', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'rag_acceptance_[a-z0-9_]{1,38}', args.schema):
        parser.error('an existing isolated acceptance schema is required')
    if args.runtime_url.rstrip('/') != 'http://127.0.0.1:8094':
        parser.error('this acceptance is bounded to the verified loopback runtime')
    if len(args.source) != 2:
        parser.error('exactly the two authorized PDF sources are required')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {'status': 'started', 'at_utc': datetime.now(timezone.utc).isoformat(),
              'schema': args.schema, 'runtime_url': args.runtime_url,
              'protocol': 2, 'sdk_runs_attempted': 0, 'ocr_requests': 0,
              'embedding_requests': 0, 'cache_query_embeddings_used': 0,
              'scope': 'SDKRuntime consumer; not full Agentic graph or browser',
              'usage': None, 'actual_cost_cny': None,
              'cost_note': 'Runtime SSE exposes no model token usage; billing and internal model-call count unknown.'}
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)

    def save():
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    engine = None
    phase = 'configuration'
    try:
        load_dotenv(args.env_file, override=True)
        os.environ.update(RAG_ENGINE='postgres', RAG_SEARCH_MODE='vector',
            RAG_DATABASE_SCHEMA=args.schema,
            RAG_DATA_DIR=str(args.cache_dir / (args.schema + '-originals')),
            ASSISTANT_RUNTIME_URL=args.runtime_url, ASSISTANT_RUNTIME_TOKEN='',
            ASSISTANT_RUNTIME_RESOURCE_FILE=str(args.runtime_resource_file),
            RAG_RERANK_PROVIDER='disabled', PKULAW_MCP_ENABLED='false',
            RAG_WEB_CONTEXT_ENABLED='false', RAG_ANSWER_TIMEOUT_SECONDS='90')
        import httpx
        from sqlalchemy import text
        from app.config import settings
        from app.database import sql_engine
        from app.runtime_client import SDKRuntime, RuntimeErrorResponse, runtime_token
        from app.evidence_context import runtime_payload
        from run_cached_rds_acceptance import load_cache, EXPECTED_SOURCE_HASHES, EXPECTED_TOP_CITATIONS

        phase = 'readyz'
        runtime = SDKRuntime()
        response = httpx.get(args.runtime_url + '/readyz',
            headers={'Authorization': 'Bearer ' + runtime_token()}, timeout=5)
        report['readyz_http'] = response.status_code
        body = response.json()
        report['readyz'] = {key: body.get(key) for key in ('status', 'configured', 'assistant_protocol')}
        assert response.status_code == 200 and report['readyz'] == {
            'status': 'ready', 'configured': True, 'assistant_protocol': 2}, 'runtime not protocol-2 ready'

        phase = 'cache_and_existing_schema'
        _, _, _, queries, _ = load_cache(args.cache_dir, args.source,
            settings.EMBEDDING_MODEL, settings.EMBEDDING_DIMENSIONS)
        query = next(q for q in queries if hashlib.sha256(q.encode()).hexdigest()[:12] == '755a417652d2')
        sql = sql_engine()

        def snapshot():
            with sql.connect() as connection:
                connection.exec_driver_sql('SET TRANSACTION READ ONLY')
                rows = connection.execute(text(f'SELECT id,sha256,state,chunk_count,updated_at FROM {args.schema}.documents ORDER BY id')).all()
                assert len(rows) == 2 and {r[1] for r in rows} == EXPECTED_SOURCE_HASHES
                assert all(r[2] == 'ready' for r in rows)
                return [list(map(str, row)) for row in rows]

        before = snapshot()
        import app.postgres_engine as module

        def cached_embeddings(self, texts):
            assert all(value in queries for value in texts), 'query embedding cache miss; external calls forbidden'
            report['cache_query_embeddings_used'] += len(texts)
            return [queries[value] for value in texts]

        def forbidden_ocr(*a, **kw):
            raise AssertionError('OCR is forbidden in consumer acceptance')

        phase = 'production_retrieval'
        with patch.object(module.BailianEmbeddings, 'embed_documents', cached_embeddings), patch.object(module, 'extract_pages', forbidden_ocr):
            engine = module.PostgresEngine()
            evidence = engine.retrieve(query=query, scope='law', top_k=1)
        assert len(evidence) == 1, 'expected one actual source'
        item = evidence[0]
        source = engine.documents.get(item['document_id'])
        assert (source['sha256'], item['page_num']) == EXPECTED_TOP_CITATIONS['755a417652d2']
        original = engine.documents.original_path(item['document_id']).read_bytes()
        assert hashlib.sha256(original).hexdigest() == source['sha256'], 'original source hash mismatch'
        report['question'] = query
        report['evidence'] = {'id': '1', 'document_id': item['document_id'], 'chunk_id': item['chunk_id'],
            'name': item['document_keyword'], 'page': item['page_num'], 'sha256': source['sha256'],
            'content_sha256': hashlib.sha256(item['content'].encode()).hexdigest(),
            'quality_warning': item['metadata'].get('quality_warning'),
            'reader_url': item['reader_url']}
        # Explicitly preserve quality/validity limits in the model-visible source label.
        item = {**item, 'metadata': {**item['metadata'], 'scope': 'law',
            'verification': 'OCR未核验，仅历史原文参考，不作现行适用性判断'}}
        instructions = ('只回答用户针对所给历史资料的原文查询，不作现行法规或贷款审批结论。'
            '必须先读取本轮已授权证据工具，只能引用该工具实际返回的证据。'
            '只输出JSON对象，字段answer为简短中文回答，含[1]引用及OCR未核验提示；'
            'citations为非空数组，每项含evidence_id字符串和quote字符串。'
            'quote必须是对应原文连续的10至120字逐字短引，不能改字或添加省略号。'
            '不要markdown代码围栏，不引用未给出的资料。')
        message = '仅根据本轮历史政策问答原文回答（不核定现行效力）：' + query
        payload = runtime_payload(message=message, instructions=instructions, evidence=[item])
        assert payload['evidence'][0]['id'] == '1'

        # Observe actual SDK transport, without replacing protocol parsing or response.
        actual_send = httpx.AsyncClient.send
        async def audited_send(client, request, *a, **kw):
            assert request.method == 'POST' and request.url.path == '/runs'
            assert report['sdk_runs_attempted'] == 1
            result = await actual_send(client, request, *a, **kw)
            report['runs_http'] = result.status_code
            report['runs_content_type'] = result.headers.get('content-type')
            lines = result.aiter_lines
            async def observed_lines():
                async for line in lines():
                    if line.startswith('data:'):
                        try:
                            event = json.loads(line[5:])
                            report.setdefault('sse_events', []).append(event.get('event'))
                            if event.get('event') == 'tool':
                                report.setdefault('tool_events', []).append(event.get('tool'))
                            if event.get('event') == 'assistant_result':
                                report['assistant_result_nonempty'] = bool(event.get('answer'))
                        except ValueError:
                            pass
                    yield line
            result.aiter_lines = observed_lines
            return result

        phase = 'single_real_sdk_run'
        report['sdk_runs_attempted'] = 1
        save()
        start = time.monotonic()
        with patch.object(httpx.AsyncClient, 'send', audited_send):
            answer = runtime.complete(message=message, instructions=instructions, evidence=[item], timeout_seconds=90)
        report['generation_seconds'] = round(time.monotonic() - start, 3)
        report['raw_answer'] = answer
        phase = 'citation_checks'
        value = json.loads(answer)
        assert isinstance(value.get('answer'), str) and value['answer'].strip()
        assert '[1]' in value['answer'] and 'OCR' in value['answer'] and '未核验' in value['answer']
        assert set(re.findall(r'\[(\d+)\]', value['answer'])) == {'1'}, 'unknown inline citation'
        citations = value.get('citations')
        assert isinstance(citations, list) and citations, 'missing citations'
        for citation in citations:
            assert citation.get('evidence_id') == '1', 'unknown evidence id'
            quote = citation.get('quote')
            assert isinstance(quote, str) and 10 <= len(quote) <= 120 and quote in item['content'], 'quote not a literal source span'
        assert any(t.get('name') == 'read_authorized_evidence' and t.get('status') == 'completed'
                   for t in report.get('tool_events', [])), 'no completed evidence tool event'
        assert report.get('runs_http') == 200 and report.get('assistant_result_nonempty')
        assert snapshot() == before, 'existing document state changed'
        report.update(status='passed', citations_exact=True, source_hash_verified=True,
            document_metadata_unchanged=True, answer=value,
            limitations=['Exact query embedding cache; no fresh OCR/Embedding',
                         'One reference question and one SDK run; not Agentic graph or browser acceptance',
                         'Literal quote and ID checks, not independent business/legal answer grading',
                         'OCR not human verified; current legal applicability not approved',
                         '8127 service configuration remains unchanged'])
    except Exception as exc:
        report.update(status='failed', failed_phase=phase, exception_type=type(exc).__name__)
        # Only known SDK failures are safe to include verbatim; database exceptions
        # can contain resource details and must remain outside committed reports.
        if type(exc).__name__ == 'RuntimeErrorResponse' or isinstance(exc, (AssertionError, json.JSONDecodeError)):
            report['error'] = str(exc)[:400]
    finally:
        if engine is not None:
            engine.executor.shutdown(wait=True)
        save()
    print(json.dumps({'status': report['status'], 'phase': report.get('failed_phase'),
                      'runs': report['sdk_runs_attempted'], 'report': str(args.output)}, ensure_ascii=False))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
