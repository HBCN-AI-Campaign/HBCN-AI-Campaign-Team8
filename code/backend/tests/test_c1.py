import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from app.business_review.c1 import C1Client, Question, decide
from app.business_review.c1_workflow import run_c1
from app.business_review.service import _has_complete_source_location


class C1Tests(unittest.TestCase):
    def client(self, handler):
        return C1Client('https://jev.test/v1','private','https://llm.test/v1','private',
                        transport=httpx.MockTransport(handler))

    def test_boundaries_agreement_disagreement_and_unknown(self):
        seen=[]
        def handle(request):
            body=json.loads(request.content); seen.append(body)
            if request.url.path.endswith('/systemone'):
                return httpx.Response(200,json={'model':'jev-1.14.0','answers':{
                    'a':{'noul':.9},'b':{'noul':.1},'c':{'noul':.6},
                    'd':{'noul':.4},'e':{'noul':.55},'f':{'noul':True}}})
            if body['model']=='deepseek-v4.1-flash':
                answer={'c':'yes','d':'yes','e':'unknown'}
            else:
                answer={'d':'no','e':'unknown'}
            return httpx.Response(200,json={'model':body['model'],'choices':[{
                'finish_reason':'stop','message':{'content':json.dumps({'answers':answer})}}]})
        client=self.client(handle)
        try:
            result=decide('input',[Question(x,'proposition') for x in 'abcdef'],client)['items']
            self.assertEqual({k:(v['value'],v['stage']) for k,v in result.items()}, {
                'a':(True,'jev'),'b':(False,'jev'),'c':(True,'deepseek_agreement'),
                'd':(False,'glm'),'e':(None,'human'),'f':(None,'human')})
            self.assertEqual(len(client.calls),3)
            self.assertNotIn('p_jev',seen[2]['messages'][1]['content'])
            self.assertNotIn('expect',str(seen))
            self.assertFalse(seen[1]['enable_thinking'])
            self.assertTrue(seen[2]['enable_thinking'])
        finally:client.close()

    def test_timeout_or_invalid_probability_never_passes(self):
        for answer in [None,{}, {'noul':float('inf')},{'noul':1.1},{'noul':'0.99'}]:
            with self.subTest(answer=answer):
                def handle(request):
                    if answer is None: raise httpx.ReadTimeout('private body',request=request)
                    # JSON encoding does not allow infinity; use raw bytes for hostile response.
                    return httpx.Response(200,content=json.dumps({'answers':{'q':answer}}))
                client=self.client(handle)
                try:
                    row=decide('state',[Question('q','prop')],client)['items']['q']
                    self.assertIsNone(row['value']);self.assertEqual(row['stage'],'human')
                    self.assertNotIn('private body',str(client.calls))
                finally:client.close()

    def test_jev_http_error_trace_keeps_only_allowlisted_metadata(self):
        private_message = "private customer data and upstream diagnostics"
        def handle(request):
            if request.url.path.endswith('/systemone'):
                return httpx.Response(400, json={'error': {
                    'type': 'invalid_request_error', 'code': 'invalid_parameter',
                    'message': private_message, 'param': 'state'}})
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': '{"items":[{"id":"q","status":"needs_review"}]}'}}]})

        client = self.client(handle)
        try:
            with patch('app.business_review.c1.run_business_analysis', return_value={
                'items': [{'id': 'q', 'status': 'needs_review'}], 'model_trace': []}):
                result = decide('state', [Question('q', '核对')], client)
            jev_trace = result['items']['q']['trace'][0]
            self.assertEqual(jev_trace['error'], 'http_400')
            self.assertEqual(jev_trace['response_status'], 400)
            self.assertEqual(jev_trace['response_error_category'], 'invalid_request')
            self.assertEqual(jev_trace['response_content_type'], 'application/json')
            self.assertEqual(jev_trace['question_count'], 1)
            self.assertNotIn(private_message, str(jev_trace))
            self.assertNotIn('state', str(jev_trace))
            self.assertEqual(result['items']['q']['route'], 'llm_fallback')
        finally:
            client.close()

    def test_jev_nested_max_tokens_error_is_safe_and_falls_back_for_all_ids(self):
        private_message = "secret token details"
        ids = ["r1", "r2", "r3"]

        def handle(request):
            if request.url.path.endswith('/systemone'):
                return httpx.Response(400, json={"detail": {
                    "error_type": "max_tokens_exceeded", "message": private_message}})
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps({"items": [
                    {"id": rid, "status": "needs_review"} for rid in ids]})}}]})

        client = self.client(handle)
        try:
            with patch('app.business_review.c1.run_business_analysis', return_value={
                    'items': [{'id': rid, 'status': 'needs_review'} for rid in ids],
                    'model_trace': []}) as sdk:
                result = decide('state', [Question(rid, '核对') for rid in ids], client)
            trace = result['items']['r1']['trace'][0]
            self.assertEqual(trace['response_error_category'], 'input_too_large')
            self.assertNotIn(private_message, str(trace))
            self.assertEqual(set(result['items']), set(ids))
            sdk.assert_called_once()
        finally:
            client.close()

    def test_jev_unknown_http_error_does_not_expose_upstream_body(self):
        private_message = "secret response body"
        client = self.client(lambda request: httpx.Response(400, content=private_message,
            headers={'content-type': 'text/plain'}))
        try:
            _, trace = client.jev('state', [Question('q', '核对')])
            self.assertEqual(trace['response_error_category'], 'unknown_http_rejection')
            self.assertEqual(trace['response_content_type'], 'text/plain')
            self.assertNotIn(private_message, str(trace))
        finally:
            client.close()

    def test_jev_malformed_error_metadata_stays_unknown_and_does_not_break_fallback(self):
        client = self.client(lambda request: httpx.Response(400, json={
            'error': {'type': ['invalid_request_error'], 'code': {'value': 'invalid_parameter'}}}))
        try:
            _, trace = client.jev('state', [Question('q', '核对')])
            self.assertEqual(trace['response_error_category'], 'unknown_http_rejection')
            self.assertEqual(trace['error'], 'http_400')
        finally:
            client.close()

    def test_duplicate_ids_rejected_before_network(self):
        client=self.client(lambda r:self.fail('must not call'))
        try:
            with self.assertRaises(ValueError):decide('state',[Question('q','a'),Question('q','b')],client)
        finally:client.close()

    def test_malformed_choice_is_contained_and_next_question_can_run(self):
        for bad in (None, 1, 'invalid', [], {'message': []},
                    {'finish_reason': 'stop', 'message': 1}):
            with self.subTest(choice=bad):
                calls = []
                def handle(request):
                    body = json.loads(request.content)
                    calls.append(body['model'])
                    if body['model'] == 'jev-latest':
                        return httpx.Response(200, json={'answers': {'q': {'noul': .5}}})
                    choice = bad if body['model'] == 'glm-5.3' else {
                        'finish_reason': 'stop', 'message': {'content': '{"answers":{"q":"unknown"}}'}}
                    return httpx.Response(200, json={'choices': [choice]})
                client = self.client(handle)
                try:
                    for _ in range(2):
                        row = decide('state', [Question('q', '核对')], client)['items']['q']
                        self.assertIsNone(row['value'])
                        self.assertEqual(row['service_error'], 'invalid_response')
                    self.assertEqual(len(calls), 6)
                finally:
                    client.close()

    def test_output_budget_diagnostics_do_not_turn_partial_or_empty_body_into_a_vote(self):
        for finish, content, issue in [('length', '{"answers":{"q":"yes"', 'output_truncated'),
                                        ('stop', '', 'empty_content'),
                                        ('stop', '{invalid', 'invalid_answer_json')]:
            with self.subTest(finish=finish, content=content):
                client = self.client(lambda request: httpx.Response(200, json={
                    'usage': {'completion_tokens': 8192}, 'choices': [{
                        'finish_reason': finish,
                        'message': {'content': content, 'reasoning_content': 'private reasoning'}}]}))
                try:
                    answers, trace = client.llm('glm-5.3', 'state', [Question('q', '核对')])
                    self.assertIsNone(answers['q'])
                    self.assertEqual(trace['error'], 'invalid_response')
                    self.assertEqual(trace['response_issue'], issue)
                    self.assertEqual(trace['finish_reason'], finish)
                    self.assertTrue(trace['output_budget_reached'])
                    self.assertEqual(trace['content_chars'], len(content))
                    self.assertEqual(trace['reasoning_chars'], len('private reasoning'))
                    self.assertNotIn('private reasoning', str(trace))
                    self.assertEqual(len(client.calls), 1)
                finally:
                    client.close()

    def test_complete_fenced_json_is_a_valid_unknown_answer(self):
        client = self.client(lambda request: httpx.Response(200, json={
            'choices': [{'finish_reason': 'stop', 'message': {
                'content': '```json\n{"answers":{"q":"unknown"}}\n```'}}]}))
        try:
            answers, trace = client.llm('deepseek-v4.1-flash', 'state', [Question('q', '核对')])
            self.assertIsNone(answers['q'])
            self.assertIsNone(trace['error'])
            self.assertTrue(trace['json_fence_removed'])
            self.assertEqual(trace['answer_states']['q'], 'unknown')
        finally:
            client.close()

    def test_glm_has_separate_read_budget_and_keeps_thinking_with_compact_structured_state(self):
        seen = []
        original = {'evidence': [{'value': '同一商品', 'issues': ['LOW_OCR_SCORE'],
                                  'source': {'page': 1, 'bbox': [.1, .1, .2, .2]}}], 'analysis_only': True}
        def handle(request):
            body = json.loads(request.content)
            seen.append((body, request.extensions['timeout']))
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': '{"answers":{"q":"unknown"}}'}}]})
        client = self.client(handle)
        try:
            for model in ('deepseek-v4.1-flash', 'glm-5.3'):
                answer, trace = client.llm(model, json.dumps(original, ensure_ascii=False), [Question('q', '核对')])
                self.assertIsNone(answer['q'])
                self.assertIsNone(trace['error'])
                self.assertEqual(trace['answer_states']['q'], 'unknown')
            self.assertEqual(seen[0][1]['read'], 60)
            self.assertEqual(seen[1][1]['read'], 120)
            self.assertEqual(seen[1][1]['connect'], 10)
            self.assertTrue(seen[1][0]['enable_thinking'])
            self.assertEqual(seen[1][0]['max_tokens'], 8192)
            self.assertEqual(json.loads(seen[1][0]['messages'][1]['content'])['state'], original)
            self.assertEqual(client.calls[1]['read_timeout_seconds'], 120)
            self.assertTrue(client.calls[1]['thinking_enabled'])
            self.assertGreater(client.calls[1]['request_chars'], 0)
            self.assertEqual(len(client.calls), 2)
        finally:
            client.close()

    def test_glm_timeout_is_service_failure_not_evidence_failure_and_does_not_retry(self):
        requests = []
        def handle(request):
            body = json.loads(request.content)
            requests.append(body['model'])
            if body['model'] == 'jev-latest':
                return httpx.Response(200, json={'answers': {'q': {'noul': .5}}})
            if body['model'] == 'glm-5.3':
                raise httpx.ReadTimeout('private details', request=request)
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': '{"answers":{"q":"unknown"}}'}}]})
        client = self.client(handle)
        try:
            row = decide('state', [Question('q', '核对')], client)['items']['q']
            self.assertIsNone(row['value'])
            self.assertEqual(row['service_error'], 'timeout')
            self.assertIn('可重试AI', row['reason'])
            self.assertNotIn('private details', str(row))
            self.assertEqual(client.calls[-1]['timeout_phase'], 'read')
            self.assertEqual(requests, ['jev-latest', 'deepseek-v4.1-flash', 'glm-5.3'])
        finally:
            client.close()

    @patch('app.business_review.c1_workflow.decide')
    @patch('app.business_review.c1_workflow.settings')
    def test_production_adapter_preserves_hard_fail_and_missing_evidence(self,settings,decide_mock):
        settings.BUSINESS_REVIEW_C1_ENABLED=True
        settings.BUSINESS_REVIEW_C1_TIMEOUT=1
        settings.BUSINESS_REVIEW_JEV_BASE_URL='https://jev.test/v1'
        settings.BUSINESS_REVIEW_LLM_BASE_URL='https://llm.test/v1'
        findings=[{'rule_id':'DRAWDOWN_VS_FACILITY_LETTER__FACILITY','raw_status':'fail',
                   'status':'fail','requires_resolution':True},
                  {'rule_id':'SUPPORTING__GOODS_OR_SERVICE','raw_status':'warn',
                   'status':'needs_review','requires_resolution':True,'automation_blocked':True}]
        decide_mock.return_value={'items':{'SUPPORTING__GOODS_OR_SERVICE':
            {'value':None,'stage':'human','reason':'unknown'}}}
        run_c1(SimpleNamespace(documents=[]),findings,_has_complete_source_location)
        decide_mock.assert_called_once()
        self.assertEqual(decide_mock.call_args.args[1][0].id, 'SUPPORTING__GOODS_OR_SERVICE')
        self.assertTrue(all(f['requires_resolution'] for f in findings))

    @patch('app.business_review.c1_workflow.decide')
    @patch('app.business_review.c1_workflow.settings')
    def test_production_adapter_accepts_only_grounded_soft_node(self,settings,decide_mock):
        settings.BUSINESS_REVIEW_C1_ENABLED=True
        settings.BUSINESS_REVIEW_C1_TIMEOUT=1
        settings.BUSINESS_REVIEW_JEV_BASE_URL='https://jev.test/v1'
        settings.BUSINESS_REVIEW_LLM_BASE_URL='https://llm.test/v1'
        rid='DRAWDOWN_VS_FACILITY_LETTER__FACILITY'
        decide_mock.return_value={'items':{rid:{'value':True,'stage':'jev','reason':'threshold'}}}
        source={'page':1,'bbox':[0,0,20,20]}
        task=SimpleNamespace(documents=[SimpleNamespace(type_code=t,doc_code=t,
            fields={'facility':'wording'},field_sources={'facility':source})
            for t in ['FACILITY_LETTER','DRAWDOWN_INSTRUCTION']])
        findings=[{'finding_id':rid,'rule_id':rid,'raw_status':'warn',
            'status':'needs_review','requires_resolution':True}]
        run_c1(task,findings,_has_complete_source_location)
        decide_mock.assert_called_once()
        self.assertEqual(findings[0]['status'],'pass')
        self.assertFalse(findings[0]['requires_resolution'])
        self.assertEqual(len(findings[0]['c1_evidence']),2)


if __name__=='__main__':unittest.main()
