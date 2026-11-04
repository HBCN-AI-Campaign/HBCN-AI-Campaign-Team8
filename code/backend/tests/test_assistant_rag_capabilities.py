"""Offline connection badges: personal and shared never stand in for each other."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import httpx
from pydantic import SecretStr
from app.assistant_rag_scope import personal_connection, personal_config, personal_settings, NAMESPACE_CONTRACT
from app.routers.assistant import capabilities

class RagCapabilitiesTests(unittest.TestCase):
    def probe(self, handler):
        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await personal_connection(client, 41)
        with patch.object(personal_settings, 'ASSISTANT_PERSONAL_RAG_BASE_URL', 'http://personal.test'), patch.object(
            personal_settings, 'ASSISTANT_PERSONAL_RAG_TOKEN', SecretStr('offline-test')):
            return asyncio.run(run())

    def test_personal_probe_is_authenticated_current_user_handshake_only(self):
        def handler(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.url.path, '/api/v1/namespace')
            self.assertEqual(request.headers['Authorization'], 'Bearer offline-test')
            self.assertEqual(request.headers['X-RAG-Namespace'], personal_config(41)[1]['X-RAG-Namespace'])
            return httpx.Response(200,json={'contract':NAMESPACE_CONTRACT},headers={
                'X-RAG-Namespace':request.headers['X-RAG-Namespace'],
                'X-RAG-Namespace-Contract':NAMESPACE_CONTRACT,'X-RAG-Contract-Version':'1.3.3'})
        self.assertTrue(self.probe(handler))

    def test_auth_failure_and_foreign_namespace_are_unavailable(self):
        for status in (401, 200):
            with self.subTest(status=status):
                self.assertFalse(self.probe(lambda request:httpx.Response(status,
                    json={'contract':NAMESPACE_CONTRACT},headers={'X-RAG-Namespace':'u_'+'0'*32,
                    'X-RAG-Namespace-Contract':NAMESPACE_CONTRACT,'X-RAG-Contract-Version':'1.3.3'})))

    def test_missing_contract_and_transport_failure_are_unavailable(self):
        self.assertFalse(self.probe(lambda request:httpx.Response(200,json={'contract':NAMESPACE_CONTRACT},
            headers={'X-RAG-Namespace':request.headers['X-RAG-Namespace'],'X-RAG-Namespace-Contract':NAMESPACE_CONTRACT})))
        def fail(request):raise httpx.ConnectError('offline',request=request)
        self.assertFalse(self.probe(fail))

    def test_personal_and_shared_flags_remain_independent(self):
        for shared,personal in [(False,True),(True,False),(False,False),(True,True)]:
            with self.subTest(shared=shared,personal=personal), patch('app.routers.assistant.sdk_configured',return_value=True), patch(
                'app.routers.assistant.runtime_readiness',new=AsyncMock(return_value={'ready':True,'model':'offline'})), patch(
                'app.routers.assistant.rag_connection',new=AsyncMock(return_value={'ready':shared})), patch(
                'app.routers.assistant.personal_connection',new=AsyncMock(return_value=personal)) as probe:
                result=asyncio.run(capabilities(SimpleNamespace(id=41)))
                self.assertEqual(result.rag_available,shared)
                self.assertEqual(result.shared_rag_available,shared)
                self.assertEqual(result.personal_rag_available,personal)
                self.assertEqual(probe.call_args.args[1],41)
