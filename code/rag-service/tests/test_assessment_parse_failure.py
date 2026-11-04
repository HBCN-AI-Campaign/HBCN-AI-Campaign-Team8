"""Offline protection: malformed assessment cannot erase earlier checked evidence."""
import json
import unittest
from unittest.mock import Mock, patch

from app.answer_graph import build_answer_graph
from app.config import settings
from app.evidence_assessment import assess_context
from app.request_control import RequestCancelled
from app.runtime_client import RuntimeErrorResponse


def item(index, *, large=False):
    return {"document_id": f"doc-{index}", "chunk_id": str(index), "document_keyword": f"{index}.txt",
            "content": ("合成背景" * 950 if large else "合成原文") + str(index),
            "similarity": .8, "metadata": {"scope": "business_rules"}}


def assessment(selected):
    return json.dumps({"relevant": True, "sufficient": True, "selected": selected, "missing": []})


class ParseFailureTests(unittest.TestCase):
    def test_second_batch_bad_json_or_selection_preserves_only_first_support(self):
        for bad, category in (("private-response-not-json", "invalid_json"),
                              (assessment([2]), "invalid_selection")):
            with self.subTest(category=category), self.assertLogs("app.evidence_assessment", level="WARNING") as logs:
                complete = Mock(side_effect=[assessment([1]), bad])
                result = assess_context(complete=complete, query="q",
                                        candidates=[item(i) for i in range(21)], conversation=[])
                self.assertEqual([v["chunk_id"] for v in result.selected], ["0"])
                self.assertFalse(result.assessment.sufficient)
                self.assertEqual(result.stop_reason, "invalid_assessment")
                self.assertFalse(result.coverage["selection_checked"])
                self.assertFalse(result.coverage["input_complete"])
                self.assertEqual(result.coverage["candidate_count"], 21)
                self.assertEqual(result.coverage["presented_windows"], 21)
                self.assertEqual(result.coverage["planned_batch_count"], 2)
                self.assertEqual(result.coverage["validated_batch_count"], 1)
                self.assertEqual(result.coverage["selected_windows"], 1)
                self.assertEqual(result.coverage["failure"]["phase"], "batch_parse")
                self.assertEqual(result.coverage["failure"]["batch_index"], 2)
                self.assertEqual(result.coverage["failure"]["error_category"], category)
                self.assertNotIn("private-response", str(logs.output))
                self.assertEqual(complete.call_count, 2)

    def test_joint_bad_json_retains_batch_selections_without_joint_sufficiency(self):
        complete = Mock(side_effect=[assessment([1]), assessment([1]), "not JSON"])
        with self.assertLogs("app.evidence_assessment", level="WARNING"):
            result = assess_context(complete=complete, query="q", candidates=[item(i) for i in range(21)], conversation=[])
        self.assertEqual([v["chunk_id"] for v in result.selected], ["0", "20"])
        self.assertFalse(result.assessment.sufficient)
        self.assertEqual(result.stop_reason, "invalid_assessment")
        self.assertTrue(result.coverage["input_complete"], "all original batches were presented")
        self.assertFalse(result.coverage["selection_checked"], "joint parse did not pass")
        self.assertEqual(result.coverage["validated_batch_count"], 2)
        self.assertEqual(result.coverage["failure"]["phase"], "joint_parse")
        self.assertEqual(complete.call_count, 3)

    def test_first_batch_failure_never_promotes_unchecked_candidates(self):
        with self.assertLogs("app.evidence_assessment", level="WARNING"):
            result = assess_context(complete=Mock(return_value="not JSON"), query="q", candidates=[item(0)], conversation=[])
        self.assertEqual(result.selected, [])
        self.assertFalse(result.assessment.relevant)
        self.assertFalse(result.assessment.sufficient)
        self.assertEqual(result.coverage["validated_batch_count"], 0)
        self.assertEqual(result.coverage["selected_windows"], 0)

    def test_validation_diagnostics_redact_unknown_field_names_values_and_messages(self):
        sentinel = "PRIVATE_SENTINEL_\u79d8\u5bc6"
        bad = json.dumps({"relevant": True, "sufficient": True, "selected": [True], sentinel: sentinel})
        with self.assertLogs("app.evidence_assessment", level="WARNING") as logs:
            result = assess_context(complete=Mock(return_value=bad), query=sentinel,
                                    candidates=[item(0)], conversation=[])
        failure = result.coverage["failure"]
        self.assertEqual(failure["error_category"], "schema_validation")
        self.assertIn(["selected", 0], failure["validation_locations"])
        self.assertIn(["unknown_field"], failure["validation_locations"])
        self.assertNotIn("PRIVATE_SENTINEL", json.dumps(result.coverage) + str(logs.output))
        self.assertNotIn("合成原文", str(logs.output))

    def test_type_failure_is_classified_without_exception_message(self):
        with patch("app.evidence_assessment._parse", side_effect=TypeError("PRIVATE_SENTINEL")), \
                self.assertLogs("app.evidence_assessment", level="WARNING") as logs:
            result = assess_context(complete=Mock(return_value=assessment([1])), query="q", candidates=[item(0)], conversation=[])
        self.assertEqual(result.coverage["failure"]["error_category"], "type_error")
        self.assertNotIn("PRIVATE_SENTINEL", str(logs.output))

    def test_source_changed_during_next_batch_or_joint_still_clears_all_support(self):
        for prefix in ([assessment([1])], [assessment([1]), assessment([1])]):
            with self.subTest(completed_batches=len(prefix)):
                complete = Mock(side_effect=[*prefix, RuntimeErrorResponse("private message", code="source_changed")])
                result = assess_context(complete=complete, query="q", candidates=[item(i) for i in range(21)], conversation=[])
                self.assertEqual(result.selected, [])
                self.assertEqual(result.coverage["selected_windows"], 0)
                self.assertEqual(result.stop_reason, "source_withdrawn")
                self.assertFalse(result.assessment.sufficient)
                self.assertNotIn("private message", str(result.warnings))

    def test_cancellation_is_not_converted_into_parse_failure(self):
        with self.assertRaises(RequestCancelled):
            assess_context(complete=Mock(side_effect=RequestCancelled()), query="q", candidates=[item(0)], conversation=[])


class Engine:
    """Synthetic original lifecycle used by the actual graph, with no storage."""
    def __init__(self):
        self.items = [item(i, large=True) for i in range(20)]
        self.retrieve_calls = 0
        self.withdraw_on_final = False
        self.checked_ids = []

    def retrieve(self, **kwargs):
        self.retrieve_calls += 1
        return self.items

    def current_evidence(self, items):
        self.checked_ids.append([v["chunk_id"] for v in items])
        return [] if self.withdraw_on_final and len(items) == 1 else items


class GraphParseFailureTests(unittest.TestCase):
    def run_graph(self, responses, *, withdraw=False, graph_failure=None):
        engine = Engine()
        supplied_batches = []
        answers = iter(responses)

        def complete(**kwargs):
            if kwargs["stage"] == "plan":
                return '{"intent":"rule","queries":[]}'
            self.assertEqual(kwargs["stage"], "assessment", "failed check must not draft or verify")
            supplied_batches.append(kwargs["evidence"])
            response = next(answers)
            if withdraw and response == "not JSON":
                engine.withdraw_on_final = True
            return response

        runtime = Mock(complete=Mock(side_effect=complete))
        with patch.object(settings, "RAG_RETRIEVAL_CONCURRENCY", 1), \
                patch("app.answer_graph.check_legal_applicability", side_effect=graph_failure,
                      return_value=({"status": "not_checked"}, [])), \
                self.assertLogs("app.evidence_assessment", level="WARNING") as logs:
            state = build_answer_graph(engine, runtime, generate_answer=False).invoke(
                {"query": "合成查询", "scope": "business_rules", "top_k": 8})
        self.assertEqual(engine.retrieve_calls, 1, "no retry or independent query added")
        return state, engine, runtime, supplied_batches, logs

    def test_graph_returns_only_previous_supported_original_after_batch_failure(self):
        for bad in ("not JSON", assessment([99])):
            with self.subTest(bad=bad):
                state, engine, runtime, batches, _ = self.run_graph([assessment([1]), bad])
                result = state["result"]
                self.assertEqual(len(batches), 2)
                self.assertEqual(result["stop_reason"], "invalid_assessment")
                self.assertEqual(result["evidence_status"], "insufficient")
                self.assertFalse(state["sufficient"])
                self.assertEqual(len(result["sources"]), 1)
                source = result["sources"][0]
                self.assertEqual(source["chunk_id"], batches[0][0]["chunk_id"])
                self.assertEqual(source["content"], batches[0][0]["content"])
                self.assertNotIn(source["chunk_id"], [v["chunk_id"] for v in batches[1]])
                self.assertIn([source["chunk_id"]], engine.checked_ids, "final original lifecycle still checked")
                self.assertEqual(runtime.complete.call_count, 3)

    def test_graph_joint_failure_keeps_both_batch_supports_but_not_sufficiency(self):
        state, _, runtime, batches, _ = self.run_graph([assessment([1]), assessment([1]), "not JSON"])
        result = state["result"]
        self.assertEqual(result["evidence_status"], "insufficient")
        self.assertEqual(result["context_coverage"]["failure"]["phase"], "joint_parse")
        self.assertFalse(result["context_coverage"]["selection_checked"])
        self.assertEqual({v["chunk_id"] for v in result["sources"]}, {batches[0][0]["chunk_id"], batches[1][0]["chunk_id"]})
        self.assertEqual(runtime.complete.call_count, 4)

    def test_graph_first_failure_has_no_sources_and_no_second_batch(self):
        state, _, runtime, batches, _ = self.run_graph(["not JSON"])
        self.assertEqual(state["result"]["sources"], [])
        self.assertEqual(state["result"]["stop_reason"], "invalid_assessment")
        self.assertEqual(len(batches), 1)
        self.assertEqual(runtime.complete.call_count, 2)

    def test_final_lifecycle_removes_previous_support_after_parse_failure(self):
        state, _, _, _, _ = self.run_graph([assessment([1]), "not JSON"], withdraw=True)
        self.assertEqual(state["result"]["sources"], [])
        self.assertEqual(state["result"]["stop_reason"], "source_withdrawn")
        self.assertEqual(state["result"]["evidence_status"], "insufficient")

    def test_graph_processing_failure_is_distinct_and_does_not_log_exception_text(self):
        state, _, _, _, logs = self.run_graph([assessment([1]), "not JSON"], graph_failure=ValueError("PRIVATE_SENTINEL"))
        failure = state["result"]["context_coverage"]["failure"]
        self.assertEqual(failure["phase"], "graph_processing")
        self.assertEqual(failure["error_category"], "value_error")
        self.assertEqual(state["result"]["sources"], [])
        self.assertNotIn("PRIVATE_SENTINEL", str(logs.output))

    def test_context_preparation_failure_is_distinct_without_exposing_message(self):
        with patch("app.evidence_assessment.prepare_windows", side_effect=TypeError("PRIVATE_SENTINEL")):
            state, _, runtime, batches, logs = self.run_graph([])
        self.assertEqual(state["result"]["context_coverage"]["failure"]["phase"], "context_preparation")
        self.assertEqual(state["result"]["sources"], [])
        self.assertEqual(batches, [])
        self.assertEqual(runtime.complete.call_count, 1)
        self.assertNotIn("PRIVATE_SENTINEL", str(logs.output))


if __name__ == "__main__":
    unittest.main()
