"""Complete original evidence must fit, rather than silently disappear at eight."""
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from test_query_retrieval import assess, encoded_plan, evidence


class EvidenceBudgetTests(unittest.TestCase):
    def test_twenty_originals_can_be_returned_and_small_budget_remains_incomplete(self):
        originals = [evidence(str(i), f"合成资料的独立必要条件 {i}") for i in range(20)]
        for limit in (8, 20):
            with self.subTest(limit=limit):
                engine = Mock(retrieve=Mock(return_value=originals))
                runtime = Mock(complete=Mock(side_effect=[encoded_plan(), assess(selected=list(range(1, 21)))]))
                with patch.object(settings, "SERVICE_TOKEN", "test-only"), \
                        patch("app.backend_api.postgres_engine", return_value=engine), \
                        patch("app.answer_graph.SDKRuntime", return_value=runtime):
                    client = TestClient(app)
                    try:
                        response = client.post("/api/v1/retrievals", headers={"Authorization": "Bearer test-only"},
                                               json={"query": "有哪些必要条件？", "scope": "business_rules", "top_k": limit})
                    finally:
                        client.close()
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertTrue(result["context_coverage"]["input_complete"])
                self.assertTrue(result["context_coverage"]["selection_checked"])
                self.assertNotIn("answer", result)
                self.assertEqual(len(result["sources"]), limit)
                if limit == 20:
                    self.assertEqual(result["evidence_status"], "sufficient")
                    self.assertEqual(result["stop_reason"], "sufficient")
                    self.assertEqual({item["content"] for item in result["sources"]}, {item["content"] for item in originals})
                    self.assertEqual([item["citation"] for item in result["sources"]], list(range(1, 21)))
                else:
                    self.assertEqual(result["evidence_status"], "insufficient")
                    self.assertEqual(result["stop_reason"], "evidence_budget")
                    self.assertIn("top_k至20", " ".join(result["missing"]))

    def test_invalid_budget_is_rejected_before_dependencies_on_every_enhanced_route(self):
        with patch.object(settings, "SERVICE_TOKEN", "test-only"), patch("app.backend_api.postgres_engine") as dependency:
            client = TestClient(app)
            try:
                for route in ("retrievals", "answers", "answers/stream"):
                    for limit in (0, 21, 2.5):
                        with self.subTest(route=route, limit=limit):
                            response = client.post("/api/v1/" + route, headers={"Authorization": "Bearer test-only"},
                                                   json={"query": "合成问题", "top_k": limit})
                            self.assertEqual(response.status_code, 422)
            finally:
                client.close()
            dependency.assert_not_called()

    def test_capability_and_schema_publish_the_same_bound_without_changing_default(self):
        from app.backend_api import AnswerRequest
        with patch.object(settings, "SERVICE_TOKEN", "test-only"), patch("app.main.engine_kind", return_value="postgres"):
            client = TestClient(app)
            try:
                capability = client.get("/api/v1/capabilities", headers={"Authorization": "Bearer test-only"})
                schema = client.get("/openapi.json").json()["components"]["schemas"]["AnswerRequest"]["properties"]["top_k"]
            finally:
                client.close()
        self.assertEqual(capability.json()["max_enhanced_top_k"], 20)
        self.assertEqual(schema["maximum"], 20)
        self.assertEqual(schema["minimum"], 1)
        self.assertEqual(schema["default"], 5)
        self.assertEqual(AnswerRequest(query="旧调用方问题").top_k, 5)
