import unittest
import json
import httpx
from unittest.mock import Mock, patch

from app.config import settings
from app.embedding import EMBEDDING_BATCH_SIZE, EmbeddingClient, EmbeddingError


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


if __name__ == "__main__":
    unittest.main()
