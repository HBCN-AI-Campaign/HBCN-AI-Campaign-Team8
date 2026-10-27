import json
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

import httpx
from pydantic import SecretStr
from fastapi.testclient import TestClient

from app.answer_graph import build_answer_graph
from app.config import settings
from app.rerank import HTTPReranker, RerankError


def evidence(key):
    return {"content": "synthetic " + key, "document_id": key, "document_keyword": key,
            "chunk_id": key, "similarity": None, "metadata": {"source_fusion": {"score_type": "rrf"}}}


@contextmanager
def enabled():
    with patch.object(settings, "RAG_RERANK_PROVIDER", "cohere_compatible"), \
            patch.object(settings, "RAG_RERANK_URL", "http://127.0.0.1:9876/v2/rerank"), \
            patch.object(settings, "RAG_RERANK_MODEL", "synthetic-model"), \
            patch.object(settings, "RAG_RERANK_TOKEN", SecretStr("test-only")):
        yield


def reranker(handler):
    return HTTPReranker(client_factory=lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs))


class DedicatedRerankTests(unittest.TestCase):
    def test_vllm_full_tail_and_explicit_no_truncation_with_activated_scores(self):
        original = [evidence('A'), evidence('B')]
        original[1]['content'] = '合成中英条件 bilingual condition. ' * 1000 + 'EXCEPTION: 不得把 USD 5000 改成 USD 500。'
        frozen = json.dumps(original, ensure_ascii=False)

        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body, {'model':'synthetic-model', 'query':'USD 5000 金额不符怎么办？',
                'documents':[item['content'] for item in original], 'top_n':2,
                'max_tokens_per_query':0, 'max_tokens_per_doc':0, 'truncate_prompt_tokens':None,
                'use_activation':True, 'instruction':'Given a web search query, retrieve relevant passages that answer the query.'})
            self.assertTrue(body['documents'][1].endswith('EXCEPTION: 不得把 USD 5000 改成 USD 500。'))
            return httpx.Response(200, json={'results':[{'index':0,'relevance_score':.2},
                {'index':1,'relevance_score':.9,'document':{'text':'must not replace original'}}]})

        with enabled(), patch.object(settings, 'RAG_RERANK_PROVIDER', 'vllm'):
            ranked, status = reranker(handler).rerank(query='USD 5000 金额不符怎么办？', evidence=original)
        self.assertEqual(status, 'ok')
        self.assertEqual([item['document_id'] for item in ranked], ['B','A'])
        self.assertEqual(ranked[0]['content'], original[1]['content'])
        self.assertEqual(json.dumps(original, ensure_ascii=False), frozen)
        self.assertEqual(ranked[0]['metadata']['source_fusion'], original[1]['metadata']['source_fusion'])
        metadata = ranked[0]['metadata']['rerank']
        self.assertEqual(metadata['max_tokens_per_doc'], 0)
        self.assertFalse(metadata['local_truncation'])
        self.assertEqual(metadata['truncation_status'], 'not_verified')
        self.assertIn('server_behavior_not_verified', metadata['token_limit_handling'])

    def test_vllm_over_context_rejection_stops_graph_without_retry_or_fallback(self):
        for generate_answer in (False, True):
            engine, runtime = Mock(), Mock()
            engine.retrieve.return_value = [evidence('A')]
            runtime.complete.return_value = '{"intent":"rule","queries":[]}'
            handler = Mock(return_value=httpx.Response(400, json={'error':{'message':'private context limit'}}))
            with self.subTest(generate_answer=generate_answer), enabled(), patch.object(settings, 'RAG_RERANK_PROVIDER', 'vllm'):
                result = build_answer_graph(engine, runtime, generate_answer=generate_answer,
                    reranker=reranker(handler)).invoke({'query':'合成金额核对','scope':'business_rules','top_k':5})['result']
            self.assertEqual(result['stop_reason'], 'rerank_unavailable')
            self.assertEqual(result['sources'], [])
            self.assertEqual(handler.call_count, 1)
            self.assertEqual(runtime.complete.call_count, 1)
            self.assertEqual(runtime.complete.call_args.kwargs['stage'], 'plan')
            self.assertNotIn('private context limit', str(result))

    def test_vllm_raw_logits_and_incomplete_mapping_are_rejected(self):
        for results in ([{'index':0,'relevance_score':7.625}], [],
                        [{'index':0,'relevance_score':.9},{'index':0,'relevance_score':.2}]):
            with self.subTest(results=results), enabled(), patch.object(settings,'RAG_RERANK_PROVIDER','vllm'), self.assertRaises(RerankError):
                reranker(lambda request:httpx.Response(200,json={'results':results})).rerank(query='q',evidence=[evidence('A')])

    def test_http_403_stops_graph_without_assessment_rewrite_or_answer_calls(self):
        for generate_answer in (False, True):
            engine,runtime=Mock(),Mock();engine.retrieve.return_value=[evidence('A')]
            runtime.complete.return_value='{"intent":"rule","queries":[]}'
            handler=Mock(return_value=httpx.Response(403,text='provider-private-error'))
            with self.subTest(generate_answer=generate_answer),enabled(),patch.object(settings,'RAG_RERANK_PROVIDER','dashscope'):
                result=build_answer_graph(engine,runtime,generate_answer=generate_answer,reranker=reranker(handler)).invoke({'query':'合成金额核对','scope':'business_rules','top_k':5})['result']
            self.assertEqual(result['stop_reason'],'rerank_unavailable')
            self.assertEqual(result['rerank_status'],'unavailable');self.assertEqual(result['sources'],[])
            self.assertEqual(result['retrieval_rounds'],1)
            self.assertFalse(result['context_coverage']['selection_checked'])
            self.assertEqual(runtime.complete.call_count,1);self.assertEqual(handler.call_count,1)
            self.assertEqual(runtime.complete.call_args.kwargs['stage'],'plan')
            self.assertTrue(result['missing']);self.assertNotIn('provider-private-error',str(result))
            if generate_answer:
                self.assertIn('专用重排服务未完成',result['answer'])
                self.assertNotIn('知识库没有足够证据',result['answer'])

    def test_capability_requires_complete_configuration_but_never_calls_provider(self):
        from app.main import app
        with enabled(),patch.object(settings,'RAG_RERANK_PROVIDER','dashscope'),patch('app.main.engine_kind',return_value='postgres'),patch.object(settings,'SERVICE_TOKEN','test-only'),patch('app.rerank.HTTPReranker._request') as call:
            client=TestClient(app)
            try:
                for token,url,expected in [('', 'http://127.0.0.1/rerank',False),('explicit','javascript:bad',False),('explicit','http://127.0.0.1/rerank',True)]:
                    with self.subTest(url=url),patch.object(settings,'RAG_RERANK_TOKEN',SecretStr(token)),patch.object(settings,'RAG_RERANK_URL',url):
                        response=client.get('/api/v1/capabilities',headers={'Authorization':'Bearer test-only'})
                        self.assertEqual(response.status_code,200)
                        self.assertEqual(response.json()['dedicated_reranking'],expected)
                call.assert_not_called()
            finally:client.close()

    def test_dashscope_explicit_nested_protocol_preserves_originals_and_mapping(self):
        original = [evidence('A'), evidence('B')]
        def handler(request):
            self.assertEqual(json.loads(request.content), {
                'model':'synthetic-model', 'input':{'query':'合成问题 USD 5000', 'documents':['synthetic A','synthetic B']},
                'parameters':{'top_n':2,'return_documents':False,'instruct':'Given a web search query, retrieve relevant passages that answer the query.'}})
            return httpx.Response(200,json={'output':{'results':[{'index':1,'relevance_score':.9,'document':{'text':'must not replace original'}},{'index':0,'relevance_score':.1}]},'usage':{'total_tokens':100}})
        with enabled(), patch.object(settings,'RAG_RERANK_PROVIDER','dashscope'):
            ranked,status=reranker(handler).rerank(query='合成问题 USD 5000',evidence=original)
        self.assertEqual(status,'ok')
        self.assertEqual([item['content'] for item in ranked],['synthetic B','synthetic A'])
        self.assertEqual(ranked[0]['metadata']['source_fusion'],original[1]['metadata']['source_fusion'])
        self.assertFalse(ranked[0]['metadata']['rerank']['local_truncation'])
        self.assertNotIn('max_tokens_per_doc',ranked[0]['metadata']['rerank'])
        self.assertNotIn('rerank',original[1]['metadata'])

    def test_dashscope_malformed_payload_provider_error_and_invalid_mapping_fail_closed(self):
        payloads=[[],{'code':'Denied','message':'secret-provider-error'},{'results':[]},{'output':None},
            {'output':{'results':[{'index':0,'relevance_score':.1},{'index':0,'relevance_score':.9}]}},
            {'output':{'results':[{'index':False,'relevance_score':.1},{'index':1,'relevance_score':float('nan')}]}}]
        for value in payloads:
            with self.subTest(payload=value),enabled(),patch.object(settings,'RAG_RERANK_PROVIDER','dashscope'),self.assertRaises(RerankError) as caught:
                reranker(lambda request:httpx.Response(200,json=value)).rerank(query='q',evidence=[evidence('A'),evidence('B')])
            self.assertNotIn('secret-provider-error',str(caught.exception))

    def test_dashscope_never_borrows_embedding_token(self):
        factory=Mock()
        with enabled(),patch.object(settings,'RAG_RERANK_PROVIDER','dashscope'),patch.object(settings,'RAG_RERANK_TOKEN',SecretStr('')),patch.object(settings,'BAILIAN_API_KEY','unrelated-token'),self.assertRaises(RerankError):
            HTTPReranker(client_factory=factory).rerank(query='q',evidence=[evidence('A')])
        factory.assert_not_called()

    def test_request_size_budget_rejects_before_network_and_never_truncates(self):
        for provider in ('cohere_compatible','dashscope','vllm'):
            factory=Mock()
            original=evidence('A');original['content']='USD 5000 不得更改。'*20
            frozen=json.dumps(original,ensure_ascii=False)
            with self.subTest(provider=provider),enabled(),patch.object(settings,'RAG_RERANK_PROVIDER',provider),patch('app.rerank.MAX_REQUEST_BYTES',100),self.assertRaisesRegex(RerankError,'未截断'):
                HTTPReranker(client_factory=factory).rerank(query='q',evidence=[original])
            factory.assert_not_called();self.assertEqual(json.dumps(original,ensure_ascii=False),frozen)

    def test_protocol_maps_scores_to_original_evidence_without_losing_provenance(self):
        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body["documents"], ["synthetic A", "synthetic B"])
            self.assertEqual(body["top_n"], 2)
            self.assertEqual(body["max_tokens_per_doc"], 4096)
            self.assertEqual(request.headers["Authorization"], "Bearer test-only")
            return httpx.Response(200, json={"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}]})
        with enabled():
            result, status = reranker(handler).rerank(query="question", evidence=[evidence("A"), evidence("B")])
        self.assertEqual(status, "ok")
        self.assertEqual([item["document_id"] for item in result], ["B", "A"])
        self.assertEqual(result[0]["metadata"]["source_fusion"]["score_type"], "rrf")
        self.assertEqual(result[0]["metadata"]["rerank"]["model_revision"], "unverified")
        self.assertIsNone(result[0]["similarity"])

    def test_invalid_indexes_duplicate_scores_and_nan_are_rejected(self):
        rows = [
            [{"index": 0, "relevance_score": 0.5}, {"index": 0, "relevance_score": 0.9}],
            [{"index": 0, "relevance_score": 0.5}, {"index": 2, "relevance_score": 0.9}],
            [{"index": False, "relevance_score": 0.5}, {"index": 1, "relevance_score": 0.9}],
            [{"index": 0, "relevance_score": float("nan")}, {"index": 1, "relevance_score": 0.9}],
        ]
        for results in rows:
            def handler(request):
                return httpx.Response(200, content=json.dumps({"results": results}))
            with self.subTest(results=results), enabled(), self.assertRaises(RerankError):
                reranker(handler).rerank(query="question", evidence=[evidence("A"), evidence("B")])

    def test_remote_dataflow_requires_explicit_server_configuration(self):
        factory = Mock()
        with enabled(), patch.object(settings, "RAG_RERANK_URL", "https://reranker.example/v2/rerank"), \
                patch.object(settings, "RAG_RERANK_ALLOW_EXTERNAL", False), self.assertRaises(RerankError):
            HTTPReranker(client_factory=factory).rerank(query="question", evidence=[evidence("A")])
        factory.assert_not_called()

    def test_disabled_and_empty_do_not_call_provider(self):
        factory = Mock()
        with patch.object(settings, "RAG_RERANK_PROVIDER", "disabled"):
            self.assertEqual(HTTPReranker(client_factory=factory).rerank(query="q", evidence=[]), ([], "disabled"))
        with enabled():
            self.assertEqual(HTTPReranker(client_factory=factory).rerank(query="q", evidence=[]), ([], "no_candidates"))
        factory.assert_not_called()

    def test_errors_are_safe_and_do_not_become_scores(self):
        for response in (httpx.Response(401, text="secret-provider-body"), httpx.Response(302, headers={"Location": "https://other.example"})):
            with enabled(), self.assertRaises(RerankError) as caught:
                reranker(lambda request: response).rerank(query="q", evidence=[evidence("A")])
            self.assertNotIn("secret-provider-body", str(caught.exception))

    def test_configured_failed_rerank_prevents_claiming_sufficient_evidence(self):
        engine, runtime, ranker = Mock(), Mock(), Mock()
        engine.retrieve.return_value = [evidence("A")]
        ranker.rerank.side_effect = RerankError("重排服务暂不可用")
        runtime.complete.side_effect = ['{"intent":"rule","queries":[]}', '{"relevant":true,"sufficient":true,"selected":[1]}']
        result = build_answer_graph(engine, runtime, generate_answer=False, reranker=ranker).invoke(
            {"query": "question", "scope": "law", "top_k": 5})["result"]
        self.assertEqual(result["rerank_status"], "unavailable")
        self.assertEqual(result["evidence_status"], "insufficient")
        self.assertTrue(result["missing"])


if __name__ == "__main__":
    unittest.main()
