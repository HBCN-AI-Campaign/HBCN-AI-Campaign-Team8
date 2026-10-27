"""A failed query expression must not erase independent successful evidence."""
import unittest
from unittest.mock import Mock, patch

from app.answer_graph import build_answer_graph
from app.config import settings
from test_query_retrieval import encoded_plan, assess, evidence


class PartialRetrievalTests(unittest.TestCase):
    def test_partial_failure_keeps_sources_without_claiming_complete_coverage(self):
        for generate_answer in (False, True):
            with self.subTest(generate_answer=generate_answer):
                runtime = Mock(complete=Mock(side_effect=[
                    encoded_plan(("金额差错核对流程", "general")), assess(selected=[1]),
                ]))

                def retrieve(*, query, **kwargs):
                    if query == "金额差错核对流程":
                        raise RuntimeError("synthetic provider error")
                    return [evidence("retained", "金额异常应核对原始支付指令")]

                engine = Mock(retrieve=Mock(side_effect=retrieve))
                with patch.object(settings, "RAG_RETRIEVAL_CONCURRENCY", 1):
                    state = build_answer_graph(engine, runtime, generate_answer=generate_answer).invoke(
                        {"query": "支付指令金额不符如何处理？", "scope": "business_rules", "top_k": 5})
                result = state["result"]
                self.assertEqual(engine.retrieve.call_count, 2)
                self.assertEqual(runtime.complete.call_count, 2, "partial retrieval must not generate a business conclusion")
                self.assertEqual(result["source_status"]["knowledge_base"], "partial")
                self.assertEqual(result["stop_reason"], "retrieval_partial_failure")
                self.assertFalse(state["sufficient"])
                self.assertEqual([source["chunk_id"] for source in result["sources"]], ["retained"])
                self.assertTrue(result["missing"])
                self.assertTrue(any("执行失败" in warning for warning in result["warnings"]))
                if generate_answer:
                    self.assertEqual(result["grounding"], "insufficient")
                else:
                    self.assertEqual(result["evidence_status"], "insufficient")
