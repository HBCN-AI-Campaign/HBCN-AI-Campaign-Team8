"""Shared parsing HTTP capacity; synthetic transport only, no paid calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier,Lock
import time
import unittest
from unittest.mock import patch

import httpx
from pydantic import ValidationError
from app.parsing import parallel
from app.parsing.config import ParserSettings
from app.parsing.contracts import ParseError
from app.parsing.providers import OpenAICompatibleVisionProvider


def settings(**values):
    return ParserSettings(_env_file=None,vision_base_url='https://isolated.invalid/v1',
        vision_api_key='isolated-test-only',**values)


def success_response():
    return httpx.Response(200,json={'choices':[{'finish_reason':'stop',
        'message':{'content':'{"fields":[]}'}}],'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5}})


class AiRequestSlotsTests(unittest.TestCase):
    def setUp(self):
        self.isolation=ExitStack()
        self.isolation.enter_context(patch.object(parallel,'_ai_request_gate',None))
        self.isolation.enter_context(patch.object(parallel,'_ai_request_capacity',None))
        self.addCleanup(self.isolation.close)

    def test_separate_file_pools_and_providers_share_one_process_capacity(self):
        limit=3;barrier=Barrier(limit);lock=Lock();active=0;peak=0;calls=0
        def handle(request):
            nonlocal active,peak,calls
            with lock:
                active+=1;peak=max(peak,active);calls+=1;number=calls
            try:
                if number<=limit:barrier.wait(timeout=5)
                time.sleep(.002)
                return success_response()
            finally:
                with lock:active-=1
        def file_phase(file_index):
            # Every document has its own cfg and every group its own client.
            cfg=settings(ai_request_concurrency=limit)
            def work(index,item,emit):
                with httpx.Client(transport=httpx.MockTransport(handle)) as client:
                    provider=OpenAICompatibleVisionProvider(cfg.model_copy(deep=True),client)
                    value=provider._complete('isolated',[],10)
                    return value,provider.last_usage
            return parallel.run_phase(list(range(10)),work,max_workers=8)
        with ThreadPoolExecutor(max_workers=2) as files:
            results=list(files.map(file_phase,[0,1]))
        self.assertEqual(calls,20)
        self.assertEqual(peak,limit)
        self.assertEqual(parallel._ai_request_capacity,limit)
        for values,timing in results:
            self.assertEqual(len(values),10)
            self.assertTrue(all(value=={'fields':[]} and usage['total_tokens']==5 for value,usage in values))

    def test_first_request_initializes_once_and_later_files_do_not_replace_gate(self):
        self.assertIsNone(parallel._ai_request_gate)
        with parallel.ai_request_slot(settings(ai_request_concurrency=4)) as evidence:
            self.assertEqual(evidence['capacity'],4)
            self.assertGreaterEqual(evidence['wait_seconds'],0)
        gate=parallel._ai_request_gate
        with parallel.ai_request_slot(settings(ai_request_concurrency=1)) as evidence:
            self.assertEqual(evidence['capacity'],4)
            self.assertIs(parallel._ai_request_gate,gate)

    def test_http_and_read_failures_release_slot_and_preserve_original_error_policy(self):
        cfg=settings(ai_request_concurrency=1)
        cases=[(lambda request:httpx.Response(503),'SEMANTIC_HTTP_503'),
               (lambda request:httpx.Response(200,content=b'invalid json'),'SEMANTIC_INVALID_RESPONSE')]
        def timeout(request):raise httpx.ReadTimeout('isolated',request=request)
        cases.append((timeout,'SEMANTIC_TIMEOUT'))
        for handle,code in cases:
            with self.subTest(code=code),httpx.Client(transport=httpx.MockTransport(handle)) as client:
                provider=OpenAICompatibleVisionProvider(cfg,client)
                with self.assertRaisesRegex(ParseError,code):provider._complete('isolated',[],10)
            self.assertEqual(parallel._ai_request_gate._value,1)
            with httpx.Client(transport=httpx.MockTransport(lambda request:success_response())) as client:
                provider=OpenAICompatibleVisionProvider(cfg,client)
                self.assertEqual(provider._complete('isolated',[],10),{'fields':[]})
            self.assertEqual(parallel._ai_request_gate._value,1)

    def test_slot_remains_held_until_response_body_has_been_read(self):
        cfg=settings(ai_request_concurrency=1)
        observed=[]
        class ResponseBody(httpx.SyncByteStream):
            def __iter__(stream):
                observed.append(parallel._ai_request_gate._value)
                yield b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
        with httpx.Client(transport=httpx.MockTransport(
                lambda request:httpx.Response(200,stream=ResponseBody()))) as client:
            provider=OpenAICompatibleVisionProvider(cfg,client)
            self.assertEqual(provider._complete('isolated',[],10),{})
        self.assertEqual(observed,[0])
        self.assertEqual(parallel._ai_request_gate._value,1)

    def test_explicit_new_settings_bounds_and_ordinary_page_default(self):
        expected={'ai_request_concurrency':12,'mapping_concurrency':8,
                  'semantic_context_pages':6,'max_vision_pages_per_call':3}
        for name,value in expected.items():self.assertEqual(ParserSettings.model_fields[name].default,value)
        for name,maximum in (('ai_request_concurrency',32),('mapping_concurrency',32),('semantic_context_pages',6)):
            for value in (0,maximum+1):
                with self.subTest(name=name,value=value),self.assertRaises(ValidationError):settings(**{name:value})
            self.assertEqual(getattr(settings(**{name:maximum}),name),maximum)


if __name__=='__main__':unittest.main()
