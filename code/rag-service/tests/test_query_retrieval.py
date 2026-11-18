import json
import unittest
from itertools import chain, repeat
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.answer_graph import build_answer_graph
from app.config import settings
from app.main import app
from app.query_plan import SearchQuery, plan_question
from app.retrieval_fusion import fuse_query_results


def encoded_plan(*queries, **extra):
    return json.dumps({
        "intent": "discrepancy",
        "queries": [{"text": text, "family": family} for text, family in queries],
        "user_statements": [],
        "unknown_slots": ["document_type", "field", "discrepancy_type", "amount", "currency", "subject", "business_date", "jurisdiction"],
        **extra,
    }, ensure_ascii=False)


def assess(*, selected=(), rewrite="", missing=()):
    return json.dumps({"relevant": bool(selected), "sufficient": bool(selected) and not rewrite,
                       "selected": list(selected), "rewrite": rewrite, "missing": list(missing)}, ensure_ascii=False)


def evidence(key, content, **metadata):
    return {"document_id": "doc-" + key, "chunk_id": key, "document_keyword": key + ".txt",
            "content": content, "similarity": 0.8, "metadata": metadata}


class QueryPlanTests(unittest.TestCase):
    def test_amount_generalization_keeps_exact_question_and_english_variant(self):
        query = "支付指令的5000块金额不对怎么办？"
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(
            ("支付指令金额错误的核查与更正流程", "general"),
            ("payment instruction amount discrepancy correction procedure", "translated"),
        )
        plan, warnings = plan_question(query, [], runtime)
        self.assertEqual(plan.queries[0].text, query)
        self.assertEqual({item.family for item in plan.queries}, {"exact", "general", "translated"})
        self.assertFalse(warnings)
        self.assertEqual(runtime.complete.call_args.kwargs["evidence"], [])

    def test_rewrites_cannot_invent_a_number_or_currency_even_without_spaces(self):
        for query, variant in [
            ("支付指令5000金额不对", "支付指令50000金额核查"),
            ("支付指令USD5000不对", "支付指令CNY5000不对"),
            ("支付指令5000块不对", "USD5000 payment instruction correction"),
            ("金额-5000不对", "金额5000核查"),
        ]:
            with self.subTest(query=query):
                runtime = Mock()
                runtime.complete.return_value = encoded_plan((variant, "general"))
                plan, warnings = plan_question(query, [], runtime)
                self.assertEqual([item.text for item in plan.queries], [query])
                self.assertTrue(warnings)

    def test_translation_is_not_displaced_by_earlier_synonyms(self):
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(
            ("支付指令金额核查", "exact"), ("金额错误处理流程", "general"),
            ("款项数额差异处理", "general"), ("payment amount discrepancy", "translated"),
        )
        plan, _ = plan_question("支付指令5000金额不对怎么办", [], runtime, max_queries=4)
        self.assertEqual(len(plan.queries), 4)
        self.assertTrue(any(item.family == "translated" for item in plan.queries))

    def test_only_user_history_can_supply_numbers(self):
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(("USD5000 payment instruction", "exact"))
        query = "这笔金额为什么不对？"
        for role, expected in [("assistant", 1), ("user", 2)]:
            plan, _ = plan_question(query, [{"role": role, "content": "支付指令USD5000"}], runtime)
            self.assertEqual(len(plan.queries), expected)

    def test_fact_slots_require_user_quotes_and_conflicts_remain_unknown(self):
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(
            user_statements=[
                {"slot": "document_type", "value": "支付指令", "source": "user_history", "source_index": 0, "quote": "这是支付指令"},
                {"slot": "amount", "value": "5000", "source": "user_history", "source_index": 0, "quote": "金额是 USD 5000"},
                {"slot": "currency", "value": "USD", "source": "user_history", "source_index": 0, "quote": "金额是 USD 5000"},
                {"slot": "currency", "value": "HKD", "source": "user_history", "source_index": 1, "quote": "不是 USD，是 HKD"},
                {"slot": "subject", "value": "客户甲", "source": "user_history", "source_index": 0, "quote": "助手曾猜客户甲"},
            ],
            unknown_slots=["field", "discrepancy_type", "business_date", "jurisdiction"],
        )
        history = [
            {"role": "user", "content": "这是支付指令，金额是 USD 5000"},
            {"role": "assistant", "content": "我猜是客户甲"},
            {"role": "user", "content": "不是 USD，是 HKD"},
        ]

        plan, warnings = plan_question("这笔金额为什么不对？", history, runtime)

        self.assertEqual([item.slot for item in plan.user_statements], ["document_type", "amount", "currency", "currency"])
        self.assertEqual(plan.query_context.extraction_status, "partial")
        self.assertEqual(plan.query_context.ambiguous_slots, ["currency"])
        self.assertIn("currency", plan.query_context.unknown_slots)
        self.assertTrue(any("事实槽位无法与用户原文对应" in item for item in warnings))
        self.assertFalse(plan.needs_clarification)

    def test_missing_fact_slot_contract_is_visible_as_unavailable(self):
        runtime = Mock()
        runtime.complete.return_value = '{"intent":"rule","queries":[]}'

        plan, warnings = plan_question("金额不一致如何核查？", [], runtime)

        self.assertEqual(plan.query_context.extraction_status, "unavailable")
        self.assertTrue(any("未返回结构化事实槽位" in item for item in warnings))

    def test_fact_slot_numeric_boundaries_and_multi_value_claims_are_rejected(self):
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(
            user_statements=[
                {"slot": "amount", "value": "5", "source": "current_query", "source_index": None, "quote": "金额是 5000"},
                {"slot": "amount", "value": "5000/6000", "source": "current_query", "source_index": None, "quote": "金额是 5000/6000"},
                {"slot": "amount", "value": "5,000", "source": "current_query", "source_index": None, "quote": "金额是 5,000 元"},
                {"slot": "currency", "value": "USD/HKD", "source": "current_query", "source_index": None, "quote": "币种 USD/HKD"},
                {"slot": "currency", "value": "USD", "source": "current_query", "source_index": None, "quote": "币种 USD"},
            ],
        )

        plan, warnings = plan_question("金额是 5,000 元，币种 USD", [], runtime)

        self.assertEqual([(item.slot, item.value) for item in plan.user_statements], [("amount", "5,000"), ("currency", "USD")])
        self.assertEqual(plan.query_context.extraction_status, "partial")
        self.assertIn("amount", plan.query_context.unknown_slots)
        self.assertIn("currency", plan.query_context.unknown_slots)
        self.assertTrue(any("事实槽位无法与用户原文对应" in item for item in warnings))

    def test_amount_thousands_separator_is_normalized_for_provenance(self):
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(
            user_statements=[{"slot": "amount", "value": "5000", "source": "current_query", "source_index": None, "quote": "金额是 5,000 元"}],
        )

        plan, warnings = plan_question("金额是 5,000 元", [], runtime)

        self.assertEqual([(item.slot, item.value) for item in plan.user_statements], [("amount", "5000")])
        self.assertEqual(plan.query_context.extraction_status, "provenance_checked")
        self.assertNotIn("金额", " ".join(warnings))

    def test_missing_slots_are_added_even_when_model_reports_none(self):
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(
            user_statements=[{"slot": "amount", "value": "5000", "source": "current_query", "source_index": None, "quote": "金额 5000"}],
            unknown_slots=[],
        )

        plan, _ = plan_question("金额 5000", [], runtime)

        self.assertEqual(plan.query_context.extraction_status, "provenance_checked")
        self.assertEqual(plan.query_context.unknown_slots, [
            "document_type", "field", "discrepancy_type", "currency", "subject", "business_date", "jurisdiction",
        ])

    def test_plan_is_strict_bounded_and_original_question_is_not_truncated(self):
        runtime = Mock()
        query = "金额" * 1900
        runtime.complete.return_value = encoded_plan(("金额核查", "general"))
        plan, _ = plan_question(query, [], runtime, max_queries=1)
        self.assertEqual(plan.queries[0].text, query)
        for response in ['[]', '{"intent":"rule","queries":[],"tools":["delete"]}', 'not JSON']:
            runtime.complete.return_value = response
            plan, warnings = plan_question("支付指令金额错误", [], runtime)
            self.assertEqual(len(plan.queries), 1)
            self.assertTrue(warnings)

    def test_clarification_does_not_infer_a_document_from_bare_amount(self):
        runtime = Mock()
        runtime.complete.return_value = encoded_plan(needs_clarification=True, clarification_question="5000涉及哪份单据、哪个金额字段？")
        plan, warnings = plan_question("这5000为什么不对？", [], runtime)
        self.assertTrue(plan.needs_clarification)
        self.assertNotIn("支付指令", plan.clarification_question)
        self.assertFalse(warnings)


class FusionTests(unittest.TestCase):
    def test_synonym_count_does_not_manufacture_extra_votes(self):
        first = evidence("A", "金额错误需核查")
        second = evidence("B", "payment amount discrepancy")
        base = [(SearchQuery(text="金额错误", family="general"), [first]),
                (SearchQuery(text="amount discrepancy", family="translated"), [second])]
        expanded = [*base, (SearchQuery(text="数额不符", family="general"), [first, first])]
        before = fuse_query_results(base, top_k=5)
        after = fuse_query_results(expanded, top_k=5)
        self.assertEqual([item["chunk_id"] for item in before], [item["chunk_id"] for item in after])
        self.assertEqual([item["metadata"]["retrieval"]["fusion_score"] for item in before],
                         [item["metadata"]["retrieval"]["fusion_score"] for item in after])
        self.assertIsNone(after[0]["similarity"])

    def test_reversed_source_arrival_is_deterministic_and_versions_do_not_merge(self):
        old, current = evidence("A", "旧条文", version="old"), evidence("A", "新条文", version="new")
        batches = [(SearchQuery(text="a", family="exact"), [old]), (SearchQuery(text="b", family="general"), [current])]
        result = fuse_query_results(batches, top_k=5)
        reverse = fuse_query_results(batches[::-1], top_k=5)
        self.assertEqual([item["content"] for item in result], [item["content"] for item in reverse])
        self.assertEqual(len(result), 2)


class RetrievalGraphTests(unittest.TestCase):
    def state(self, **extra):
        return {"query": "支付指令金额错误如何核查和更正？", "scope": "business_rules", "top_k": 5, **extra}

    def test_empty_first_round_recovers_and_evidence_only_does_not_generate(self):
        engine, runtime = Mock(), Mock()
        engine.retrieve.side_effect = [[], [evidence("procedure", "核查金额并按更正流程重新提交")]]
        runtime.complete.side_effect = [encoded_plan(), assess(rewrite="支付指令金额更正流程"), assess(selected=[1])]
        result = build_answer_graph(engine, runtime, generate_answer=False).invoke(self.state())["result"]
        self.assertEqual(result["evidence_status"], "sufficient")
        self.assertEqual(result["retrieval_rounds"], 2)
        self.assertEqual(result["sources"][0]["content"], "核查金额并按更正流程重新提交")
        self.assertNotIn("answer", result)
        self.assertNotIn("grounding", result)
        self.assertEqual(runtime.complete.call_count, 3)

    def test_cross_round_candidates_are_preserved_to_cover_both_parts(self):
        engine, runtime = Mock(), Mock()
        engine.retrieve.side_effect = [[evidence("check", "先比对支付指令与支持单据金额")],
                                       [evidence("correct", "金额错误须更正并重新提交")]]
        runtime.complete.side_effect = [encoded_plan(), assess(rewrite="金额错误更正重新提交流程"), assess(selected=[1, 2])]
        result = build_answer_graph(engine, runtime, generate_answer=False).invoke(self.state())["result"]
        self.assertEqual({item["document_name"] for item in result["sources"]}, {"check.txt", "correct.txt"})

    def test_ambiguous_question_skips_retrieval_and_returns_clarification(self):
        engine, runtime = Mock(), Mock()
        runtime.complete.return_value = encoded_plan(needs_clarification=True, clarification_question="请说明是哪份单据的哪个金额字段？")
        result = build_answer_graph(engine, runtime).invoke(self.state(query="这5000为什么不对？"))["result"]
        engine.retrieve.assert_not_called()
        self.assertEqual(result["stop_reason"], "clarification")
        self.assertEqual(result["retrieval_rounds"], 0)
        self.assertTrue(result["clarification_question"])

    def test_repeated_query_stops_without_repeating_a_database_call(self):
        engine, runtime = Mock(), Mock()
        engine.retrieve.return_value = []
        question = self.state()["query"]
        runtime.complete.side_effect = [encoded_plan(), assess(rewrite=question), assess(rewrite=question)]
        result = build_answer_graph(engine, runtime).invoke(self.state())["result"]
        self.assertEqual(engine.retrieve.call_count, 1)
        self.assertEqual(result["stop_reason"], "repeated_query")
        self.assertEqual(result["grounding"], "insufficient")

    def test_query_budget_and_invalid_model_selection_fail_explicitly(self):
        for response in ['{"relevant":true,"sufficient":true,"selected":[99]}',
                         '{"relevant":true,"sufficient":true,"selected":[true]}']:
            engine, runtime = Mock(), Mock()
            engine.retrieve.return_value = [evidence("A", "金额核查")]
            runtime.complete.side_effect = [encoded_plan(("payment instruction amendment", "translated")), response]
            with patch.object(settings, "RAG_MAX_RETRIEVAL_QUERIES", 1):
                result = build_answer_graph(engine, runtime).invoke(self.state())["result"]
            self.assertEqual(engine.retrieve.call_count, 1)
            self.assertEqual(result["grounding"], "insufficient")
            self.assertEqual(result["stop_reason"], "invalid_assessment")
            self.assertIn("格式异常", result["answer"])
            self.assertNotIn("知识库没有足够证据", result["answer"])

    def test_chat_prose_cannot_replace_structured_plan_or_assessment(self):
        # Reproduce the observed runtime shape with synthetic text, not private
        # business output. Even an embedded JSON example is not a valid result.
        prose = "本次仅供参考。请由人工复核。以下是资料整理，不能作为审核结论。"
        for generate_answer in (True, False):
            for response in (prose, prose + '\n' + assess(selected=[1])):
                with self.subTest(answer=generate_answer, embedded_json=response != prose):
                    engine, runtime = Mock(), Mock()
                    engine.retrieve.return_value = [evidence("A", "合成测试：金额不一致需核查")]
                    runtime.complete.side_effect = [prose, response]
                    state = self.state()
                    result = build_answer_graph(engine, runtime, generate_answer=generate_answer).invoke(state)["result"]
                    self.assertEqual(engine.retrieve.call_count, 1)
                    self.assertEqual(engine.retrieve.call_args.kwargs["query"], state["query"])
                    self.assertEqual(runtime.complete.call_count, 2)
                    self.assertEqual(result["stop_reason"], "invalid_assessment")
                    self.assertEqual(result["sources"], [])
                    self.assertFalse(result["context_coverage"]["selection_checked"])
                    self.assertIn("问题规划格式异常，已明确使用原始问题检索", result["warnings"])
                    if generate_answer:
                        self.assertEqual(result["answer_verification"]["status"], "not_run")
                        self.assertIn("格式异常", result["answer"])
                        self.assertNotIn("知识库没有足够证据", result["answer"])
                        self.assertNotIn(prose, result["answer"])
                    else:
                        self.assertEqual(result["evidence_status"], "insufficient")
                        self.assertNotIn("answer", result)

    def test_model_assessment_failure_is_not_reported_as_absent_knowledge(self):
        from app.runtime_client import RuntimeErrorResponse
        engine, runtime = Mock(), Mock()
        engine.retrieve.return_value = [evidence("A", "金额不一致须重新核对")]
        runtime.complete.side_effect = [encoded_plan(), RuntimeErrorResponse("synthetic empty model response")]
        result = build_answer_graph(engine, runtime).invoke(self.state())["result"]
        self.assertEqual(result["stop_reason"], "assessment_unavailable")
        self.assertIn("未完成原文覆盖核对", result["answer"])
        self.assertNotIn("知识库没有足够证据回答", result["answer"])

    def test_claimed_sufficiency_with_a_missing_requirement_cannot_pass(self):
        engine, runtime = Mock(), Mock()
        engine.retrieve.return_value = [evidence("A", "金额核查")]
        runtime.complete.side_effect = [encoded_plan(),
            '{"relevant":true,"sufficient":true,"selected":[1],"missing":["更正流程"]}']
        result = build_answer_graph(engine, runtime, generate_answer=False).invoke(self.state())["result"]
        self.assertEqual(result["evidence_status"], "insufficient")
        self.assertEqual(result["missing"], ["更正流程"])
        self.assertEqual(result["sources"][0]["content"], "金额核查")

    def test_evidence_budget_keeps_partial_support_and_reports_gap(self):
        engine, runtime = Mock(), Mock()
        engine.retrieve.return_value = [evidence("A", "金额核查"), evidence("B", "更正流程")]
        runtime.complete.side_effect = [encoded_plan(), assess(selected=[1, 2])]
        result = build_answer_graph(engine, runtime, generate_answer=False).invoke(self.state(top_k=1))["result"]
        self.assertEqual(result["evidence_status"], "insufficient")
        self.assertEqual(result["stop_reason"], "evidence_budget")
        self.assertEqual(len(result["sources"]), 1)
        self.assertTrue(result["missing"])

    def test_request_deadline_stops_before_database_access(self):
        engine, runtime = Mock(), Mock()
        runtime.complete.return_value = encoded_plan()
        # The start receives 100; all subsequent clock reads have exhausted the budget.
        with patch("app.answer_graph.time.monotonic", side_effect=chain([100, 100], repeat(500))):
            result = build_answer_graph(engine, runtime).invoke(self.state())["result"]
        engine.retrieve.assert_not_called()
        self.assertEqual(result["stop_reason"], "time_budget")

    def test_authenticated_enhanced_endpoint_has_no_generated_answer(self):
        engine, runtime = Mock(), Mock()
        engine.retrieve.return_value = [evidence("A", "金额错误需重新提交")]
        runtime.complete.side_effect = [
            encoded_plan(user_statements=[{
                "slot": "document_type", "value": "支付指令", "source": "current_query",
                "source_index": None, "quote": "支付指令",
            }]),
            assess(selected=[1]),
        ]
        with patch.object(settings, "SERVICE_TOKEN", "test-only"), patch("app.backend_api.postgres_engine", return_value=engine), patch("app.answer_graph.SDKRuntime", return_value=runtime):
            response = TestClient(app).post("/api/v1/retrievals", headers={"Authorization": "Bearer test-only"}, json={"query": "支付指令金额错误如何处理"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("answer", response.json())
        self.assertEqual(response.json()["sources"][0]["content"], "金额错误需重新提交")
        self.assertEqual(response.json()["query_context"]["extraction_status"], "provenance_checked")
        statement = response.json()["query_context"]["user_statements"][0]
        self.assertEqual(statement["source"], "current_query")
        self.assertIsNone(statement["source_index"])
        self.assertEqual(statement["quote"], "支付指令")


class _DiagnosticEngine:
    """最少实现：同时提供 retrieve 与带诊断的 retrieve_with_diagnostics。"""

    def __init__(self, items, diagnostics):
        self.items, self.diagnostics = items, diagnostics

    def retrieve(self, **kwargs):
        return self.items

    def retrieve_with_diagnostics(self, **kwargs):
        return self.items, self.diagnostics


class RetrievalDiagnosticsTests(unittest.TestCase):
    """把"质量门禁隐藏"与"确实没有资料"分开，不以空证据冒充后者。"""

    hidden = {"search_mode": "vector", "raw_matches": 3, "rejected_by_min_score": 0,
              "candidates_after_fusion": 3, "hidden_by_quality_gate": 3,
              "unverifiable_candidates": 0, "returned": 0}
    below = {"search_mode": "vector", "raw_matches": 2, "rejected_by_min_score": 2,
             "candidates_after_fusion": 0, "hidden_by_quality_gate": 0,
             "unverifiable_candidates": 0, "returned": 0}
    absent = {"search_mode": "vector", "raw_matches": 0, "rejected_by_min_score": 0,
              "candidates_after_fusion": 0, "hidden_by_quality_gate": 0,
              "unverifiable_candidates": 0, "returned": 0}

    def test_warnings_distinguish_the_three_empty_evidence_causes(self):
        from app.main import _retrieval_warnings
        hidden = _retrieval_warnings([], self.hidden)
        below = _retrieval_warnings([], self.below)
        absent = _retrieval_warnings([], self.absent)
        no_diagnostics = _retrieval_warnings([], None)
        self.assertEqual(len(hidden), 1)
        self.assertIn("3 条候选", hidden[0])
        self.assertIn("被质量门禁隐藏", hidden[0])
        self.assertIn("不是知识库没有资料", hidden[0])
        self.assertIn("相似度均低于当前阈值", below[0])
        self.assertEqual(absent, ["没有检索到证据；不应据此生成确定性审核结论"])
        self.assertEqual(no_diagnostics, absent)
        self.assertNotEqual(hidden[0], absent[0])

    def test_evidence_present_never_carries_an_empty_evidence_warning(self):
        from app.main import _retrieval_warnings
        self.assertEqual(_retrieval_warnings([evidence("A", "金额核查")], self.hidden), [])

    def test_mock_engine_is_not_treated_as_supporting_diagnostics(self):
        # unittest 的 Mock 对任意属性名都会自动生成 Mock；按实例查找会把
        # "引擎不支持诊断"误判成支持，这里固定住类级查找这个前提。
        from app.engine import retrieval_diagnostics_supported
        self.assertFalse(retrieval_diagnostics_supported(Mock()))
        self.assertTrue(retrieval_diagnostics_supported(_DiagnosticEngine([], self.absent)))

    def test_postgres_engine_keeps_the_old_contract_and_exposes_diagnostics(self):
        from app.postgres_engine import PostgresEngine
        self.assertTrue(callable(getattr(PostgresEngine, "retrieve_with_diagnostics", None)))
        self.assertTrue(callable(getattr(PostgresEngine, "current_evidence_with_counts", None)))
        # retrieve 仍是"只返回列表"的旧契约，调用方无需同步改动。
        import inspect
        source = inspect.getsource(PostgresEngine.retrieve)
        self.assertIn("retrieve_with_diagnostics", source)
        self.assertIn("[0]", source)

    def test_enhanced_retrieval_passes_optional_document_filter(self):
        document_id = "7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc"
        chunks = [{"document_id": document_id, "document_keyword": "名单",
                   "content_sha256": "d" * 64, "content": "合成命中", "chunk_id": "c1"},
                  {"document_id": "5f27ef56-1b3c-4a6f-9e20-b00a2619b2cc",
                   "content_sha256": "e" * 64, "content": "其他资料不得返回", "chunk_id": "c2"}]
        with patch.object(settings, "SERVICE_TOKEN", "test-only"), \
             patch("app.main._retrieve_evidence", return_value=chunks) as retrieve:
            response = TestClient(app).post("/api/v1/retrievals",
                headers={"Authorization": "Bearer test-only"},
                json={"query": "合成制裁名单查询", "document_ids": [document_id]})
        self.assertEqual(response.status_code, 200, response.text)
        retrieve.assert_called_once()
        self.assertEqual(retrieve.call_args.kwargs["document_ids"], [document_id])
        self.assertEqual(response.json()["sources"][0]["content_sha256"], "d" * 64)
        self.assertEqual([source["document_id"] for source in response.json()["sources"]], [document_id])

    def test_enhanced_retrieval_rejects_malformed_document_filter(self):
        with patch.object(settings, "SERVICE_TOKEN", "test-only"):
            response = TestClient(app).post("/api/v1/retrievals",
                headers={"Authorization": "Bearer test-only"},
                json={"query": "合成查询", "document_ids": ["not-a-uuid"]})
        self.assertEqual(response.status_code, 422)

    def test_postgres_document_filter_reaches_vector_and_lexical_channels(self):
        from app.postgres_engine import PostgresEngine
        document_id = "7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc"
        engine = object.__new__(PostgresEngine)
        engine.vectors = Mock()
        engine.vectors.similarity_search_with_score.return_value = []
        engine._require_lexical_ready = Mock()
        engine._lexical_retrieve = Mock(return_value=[])
        engine.current_evidence_with_counts = Mock(return_value=([], {
            "hidden_by_quality_gate": 0, "unverifiable_candidates": 0}))
        with patch.object(settings, "RAG_SEARCH_MODE", "hybrid"), \
             patch.object(settings, "EMBEDDING_MODEL", "test-embedding"):
            engine.retrieve_with_diagnostics(query="名单核查", scope="all", top_k=8,
                                             document_ids=[document_id])
        vector_filter = engine.vectors.similarity_search_with_score.call_args.kwargs["filter"]
        self.assertIn({"document_id": document_id}, vector_filter["$and"][1]["$or"])
        engine._lexical_retrieve.assert_called_once_with(query="名单核查", scope="all", top_k=8,
                                                        document_ids=[document_id])

    def test_authenticated_query_endpoint_reports_hidden_candidates_distinctly(self):
        with patch.object(settings, "SERVICE_TOKEN", "test-only"), \
                patch("app.main.engine_kind", return_value="postgres"), \
                patch("app.main.get_engine", return_value=_DiagnosticEngine([], self.hidden)):
            response = TestClient(app).post("/api/v1/query",
                                            headers={"Authorization": "Bearer test-only"},
                                            json={"query": "支付指令金额错误如何处理", "scope": "law"})
        self.assertEqual(response.status_code, 200, response.text)
        warnings = response.json()["warnings"]
        self.assertTrue(any("被质量门禁隐藏" in item for item in warnings), warnings)
        self.assertFalse(any("没有检索到证据" in item for item in warnings), warnings)

    def test_authenticated_query_endpoint_still_reports_absent_knowledge_plainly(self):
        with patch.object(settings, "SERVICE_TOKEN", "test-only"), \
                patch("app.main.engine_kind", return_value="postgres"), \
                patch("app.main.get_engine", return_value=_DiagnosticEngine([], self.absent)):
            response = TestClient(app).post("/api/v1/query",
                                            headers={"Authorization": "Bearer test-only"},
                                            json={"query": "支付指令金额错误如何处理", "scope": "law"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["warnings"], ["没有检索到证据；不应据此生成确定性审核结论"])

    def test_graph_reports_hidden_candidates_instead_of_absent_knowledge(self):
        # 混合情形：一条查询分支返回了可用片段，另一条分支的候选全被质量门禁
        # 隐藏。证据非空所以覆盖核对会执行，门禁计数必须出现在缺口里。
        runtime = Mock()
        runtime.complete.side_effect = [encoded_plan(), assess(selected=[1])]
        engine = _DiagnosticEngine([evidence("A", "金额核查")], self.hidden)
        result = build_answer_graph(engine, runtime, generate_answer=False).invoke(
            {"query": "支付指令金额错误如何核查和更正？", "scope": "business_rules", "top_k": 5})["result"]
        self.assertEqual(result["evidence_status"], "insufficient")
        joined = " ".join(result["missing"])
        self.assertIn("被质量门禁隐藏", joined)
        self.assertIn("不是知识库没有资料", joined)


if __name__ == "__main__":
    unittest.main()
