import unittest
import json
import httpx
from unittest.mock import patch

from app.config import settings
from app.embedding import (
    EMBEDDING_429_MAX_RETRIES,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_429_MAX_WAIT_SECONDS,
    EmbeddingClient,
    EmbeddingError,
    EmbeddingRateLimitError,
)


class EmbeddingClientTests(unittest.TestCase):
    def setUp(self):
        self.values = {
            "BAILIAN_BASE_URL": settings.BAILIAN_BASE_URL,
            "BAILIAN_API_KEY": settings.BAILIAN_API_KEY,
        }
        settings.BAILIAN_BASE_URL = "https://bailian.example/v1"
        settings.BAILIAN_API_KEY = "test-key"

    def tearDown(self):
        for key, value in self.values.items():
            setattr(settings, key, value)

    def test_embed_splits_batches_and_preserves_order(self):
        offset = 0
        batches = []

        def create_response(request):
            nonlocal offset
            payload = json.loads(request.content)
            self.assertEqual(request.headers["Authorization"], "Bearer test-key")
            size = len(payload["input"])
            batches.append(size)
            items = [
                {"index": index, "embedding": [float(offset + index)]}
                for index in reversed(range(size))
            ]
            offset += size
            return httpx.Response(200, json={"data": items})

        texts = [f"text-{index}" for index in range(EMBEDDING_BATCH_SIZE + 1)]
        original_client = httpx.AsyncClient
        with patch("app.embedding.httpx.AsyncClient", side_effect=lambda **kwargs: original_client(transport=httpx.MockTransport(create_response), **kwargs)):
            vectors = EmbeddingClient().embed(texts)
        self.assertEqual(batches, [20, 1])
        self.assertEqual(vectors, [[float(index)] for index in range(len(texts))])

    def test_diagnostics_keep_http_status_and_numeric_usage_without_private_body(self):
        for status, payload in [(403, {"error": "PRIVATE-provider-body"}), (200, {
                "data": [{"index": 0, "embedding": [1.0]}],
                "usage": {"prompt_tokens": 9, "total_tokens": 9, "secret": "PRIVATE-usage"}})]:
            async def reply(batch):
                return httpx.Response(status, json=payload)
            with patch.object(EmbeddingClient, "_post", side_effect=reply), \
                    self.assertLogs("app.embedding", level="INFO") as logs:
                if status == 403:
                    with self.assertRaises(EmbeddingError):
                        EmbeddingClient().embed(["PRIVATE-input"])
                else:
                    self.assertEqual(EmbeddingClient().embed(["PRIVATE-input"]), [[1.0]])
            output = "\n".join(logs.output)
            self.assertIn("status=" + str(status), output)
            self.assertNotIn("PRIVATE", output)
            self.assertNotIn("test-key", output)
            if status == 200:
                self.assertIn("prompt_tokens", output)

    def test_429_honors_retry_after_and_logs_only_safe_provider_diagnostics(self):
        responses = [
            httpx.Response(429, headers={"Retry-After": "3", "x-request-id": "req-123"}, json={
                "error": {"code": "Throttling", "type": "rate_limit", "message": "PRIVATE-provider-body"},
            }),
            httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]}),
        ]
        with patch.object(EmbeddingClient, "_post", side_effect=responses), \
                patch("app.embedding.time.sleep") as sleep, \
                self.assertLogs("app.embedding", level="WARNING") as logs:
            vectors = EmbeddingClient().embed(["PRIVATE-input"])

        self.assertEqual(vectors, [[1.0]])
        sleep.assert_called_once_with(3.0)
        output = "\n".join(logs.output)
        self.assertIn("provider_code=Throttling", output)
        self.assertIn("provider_type=rate_limit", output)
        self.assertIn("request_id=req-123", output)
        self.assertIn("inputs=1", output)
        self.assertIn("chars=13", output)
        self.assertNotIn("PRIVATE", output)

    def test_429_backoff_is_bounded_and_exhaustion_is_explicit(self):
        response = httpx.Response(429, headers={"Retry-After": "999999"}, json={
            "error": {"code": "quota_denied"},
        })
        with patch.object(EmbeddingClient, "_post", return_value=response) as post, \
                patch("app.embedding.time.sleep") as sleep:
            with self.assertRaisesRegex(EmbeddingRateLimitError, "HTTP 429"):
                EmbeddingClient().embed(["text"])

        self.assertEqual(post.call_count, EMBEDDING_429_MAX_RETRIES + 1)
        self.assertEqual(sleep.call_count, EMBEDDING_429_MAX_RETRIES)
        self.assertTrue(all(call.args[0] == EMBEDDING_429_MAX_WAIT_SECONDS for call in sleep.call_args_list))

    def test_429_uses_exponential_backoff_when_retry_after_is_missing(self):
        response = httpx.Response(429, json={"error": {"code": "Throttling"}})
        with patch.object(EmbeddingClient, "_post", return_value=response) as post, \
                patch("app.embedding.time.sleep") as sleep:
            with self.assertRaises(EmbeddingRateLimitError):
                EmbeddingClient().embed(["text"])

        self.assertEqual(post.call_count, EMBEDDING_429_MAX_RETRIES + 1)
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [1.0, 2.0],
        )

    def test_non_429_http_errors_are_not_retried_and_diagnostics_are_sanitized(self):
        response = httpx.Response(403, headers={"x-request-id": "bad id with spaces"}, json={
            "error": {"code": "PermissionDenied", "type": "auth", "message": "PRIVATE-provider-body"},
        })
        with patch.object(EmbeddingClient, "_post", return_value=response) as post, \
                patch("app.embedding.time.sleep") as sleep, \
                self.assertLogs("app.embedding", level="ERROR") as logs:
            with self.assertRaisesRegex(EmbeddingError, "HTTP 403"):
                EmbeddingClient().embed(["PRIVATE-input"])

        post.assert_called_once()
        sleep.assert_not_called()
        output = "\n".join(logs.output)
        self.assertIn("provider_code=PermissionDenied", output)
        self.assertIn("request_id=unknown", output)
        self.assertNotIn("PRIVATE", output)
        self.assertNotIn("bad id", output)


if __name__ == "__main__":
    unittest.main()
