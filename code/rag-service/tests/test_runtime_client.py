"""The deployed OpenCode runtime requires protocol 2 and authenticated readiness."""
import json
import unittest
from unittest.mock import Mock, patch

import httpx

from app.config import settings
from app.runtime_client import FAILURE_MESSAGES, WARNING_CODES, RuntimeErrorResponse, SDKRuntime


class RuntimeContractTests(unittest.TestCase):
    def setUp(self):
        self.url = patch.object(settings, "ASSISTANT_RUNTIME_URL", "http://runtime.test")
        self.token = patch("app.runtime_client.runtime_token", return_value="test-runtime-token")
        self.url.start()
        self.token.start()
        self.addCleanup(self.url.stop)
        self.addCleanup(self.token.stop)

    def test_readiness_checks_caller_token_and_protocol(self):
        response = httpx.Response(200, json={"status": "ready", "configured": True, "assistant_protocol": 2})
        with patch("app.runtime_client.httpx.get", return_value=response) as get:
            self.assertTrue(SDKRuntime().health())
        self.assertEqual(get.call_args.args, ("http://runtime.test/readyz",))
        self.assertEqual(get.call_args.kwargs["headers"], {"Authorization": "Bearer test-runtime-token"})

    def test_liveness_or_wrong_protocol_does_not_claim_ready(self):
        for payload in (
            {"status": "ok", "configured": True, "assistant_protocol": 2},
            {"status": "ready", "configured": True},
            {"status": "ready", "configured": True, "assistant_protocol": 1},
            {"status": "ready", "configured": True, "assistant_protocol": True},
            {"status": "ready", "configured": False, "assistant_protocol": 2},
            [],
        ):
            with self.subTest(payload=payload), patch("app.runtime_client.httpx.get", return_value=httpx.Response(200, json=payload)):
                self.assertFalse(SDKRuntime().health())
        with patch("app.runtime_client.httpx.get", return_value=httpx.Response(401)):
            self.assertFalse(SDKRuntime().health())

    def test_real_http_wire_payload_is_accepted_by_protocol_two_runtime(self):
        received = []

        def handle(request):
            payload = json.loads(request.content)
            received.append(payload)
            if request.headers.get("authorization") != "Bearer test-runtime-token":
                return httpx.Response(401)
            if payload.get("assistant_protocol") != 2:
                return httpx.Response(422)
            self.assertEqual(request.url.path, "/runs")
            self.assertEqual(payload["evidence"][0]["text"], "金额不符时应先核对原件。")
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                text='event: assistant_result\ndata: {"event":"assistant_result","answer":"已读取授权原文"}\n\n')

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        with patch("app.runtime_client.httpx.AsyncClient", return_value=client):
            result = SDKRuntime().complete(message="金额不符怎么办？", instructions="根据原文回答",
                evidence=[{"content": "金额不符时应先核对原件。", "document_keyword": "synthetic.txt", "metadata": {}}])
        self.assertEqual(result, "已读取授权原文")
        self.assertEqual(len(received), 1)

    def test_known_terminal_warning_is_preserved_for_null_missing_or_contradictory_answer(self):
        for warning, code in WARNING_CODES.items():
            for terminal in ([], [{"event": "assistant_result", "answer": None}],
                             [{"event": "assistant_result", "answer": "must not accept failed run"}]):
                with self.subTest(code=code, terminal=terminal):
                    frames = [{"event": "warning", "message": warning}, *terminal]
                    body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames)
                    response = httpx.Response(200, text=body)
                    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response))
                    with patch("app.runtime_client.httpx.AsyncClient", return_value=client), self.assertRaises(RuntimeErrorResponse) as caught:
                        SDKRuntime().complete(message="synthetic", instructions="synthetic", evidence=[])
                    self.assertEqual(caught.exception.code, code)
                    self.assertEqual(caught.exception.public_message, FAILURE_MESSAGES[code])
                    self.assertTrue(response.is_closed)

    def test_unknown_warning_and_nonobject_events_do_not_leak_or_invent_timeout(self):
        secret = "SYNTHETIC-UPSTREAM-SECRET"
        frames = [None, [], 7, {"event": "warning", "message": {"secret": secret}},
                  {"event": "warning", "message": secret}, {"event": "assistant_result", "answer": None}]
        body = "data: not-json\n\n" + "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames)
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body)))
        with patch("app.runtime_client.httpx.AsyncClient", return_value=client), self.assertRaises(RuntimeErrorResponse) as caught:
            SDKRuntime().complete(message="synthetic", instructions="synthetic", evidence=[])
        self.assertEqual(caught.exception.code, "empty_answer")
        self.assertNotIn(secret, str(caught.exception) + caught.exception.public_message)

    def test_planning_failure_reaches_json_and_sse_as_safe_error_without_retrieval(self):
        from fastapi.testclient import TestClient
        from app.main import app

        for path in ("/api/v1/retrievals", "/api/v1/answers/stream"):
            for code in ("runtime_timeout", None):
                with self.subTest(path=path, code=code):
                    engine = Mock()
                    runtime = Mock(complete=Mock(side_effect=RuntimeErrorResponse("SYNTHETIC-SECRET", code=code)))
                    with patch.object(settings, "SERVICE_TOKEN", "test-only"), \
                            patch("app.backend_api.postgres_engine", return_value=engine), \
                            patch("app.answer_graph.SDKRuntime", return_value=runtime):
                        client = TestClient(app)
                        try:
                            response = client.post(path, headers={"Authorization": "Bearer test-only"}, json={"query": "金额不符怎么办？"})
                        finally:
                            client.close()
                    engine.retrieve.assert_not_called()
                    expected = RuntimeErrorResponse("", code=code).public_message
                    if path.endswith("stream"):
                        self.assertEqual(response.status_code, 200)
                        errors = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ") and '"message"' in line]
                        self.assertEqual(errors, [{"message": expected}])
                        self.assertIn("event: error", response.text)
                        self.assertNotIn("event: result", response.text)
                    else:
                        self.assertEqual(response.status_code, 503)
                        self.assertEqual(response.json()["detail"], expected)
                    self.assertNotIn("SYNTHETIC-SECRET", response.text)

    def test_runtime_timeout_during_assessment_retains_failure_not_absent_knowledge(self):
        from app.answer_graph import build_answer_graph
        from test_query_retrieval import encoded_plan, evidence

        replies = iter([
            {"event": "assistant_result", "answer": encoded_plan()},
            {"event": "warning", "message": "OpenCode agent run timed out"},
        ])

        def handle(request):
            frame = next(replies)
            body = "data: " + json.dumps(frame) + "\n\n"
            if frame["event"] == "warning":
                body += 'data: {"event":"assistant_result","answer":null}\n\n'
            return httpx.Response(200, text=body)

        original_client = httpx.AsyncClient
        engine = Mock(retrieve=Mock(return_value=[evidence("A", "合成金额核查要求")]))
        with patch("app.runtime_client.httpx.AsyncClient", side_effect=lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs)):
            result = build_answer_graph(engine, SDKRuntime(), generate_answer=False).invoke({"query": "金额不符怎么办？", "scope": "business_rules", "top_k": 5})["result"]
        self.assertEqual(result["stop_reason"], "assessment_unavailable")
        self.assertEqual(result["evidence_status"], "insufficient")
        self.assertIn(FAILURE_MESSAGES["runtime_timeout"], result["warnings"])
        self.assertFalse(result["context_coverage"]["input_complete"])
