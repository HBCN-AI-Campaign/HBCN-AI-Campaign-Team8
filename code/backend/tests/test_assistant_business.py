import unittest
import asyncio
import hashlib
import json
import httpx
from unittest.mock import patch

from app.assistant_business import _normalize, run_business_analysis, _safe_runtime_warning


class BusinessAdapterTests(unittest.TestCase):
    def test_aggregate_field_references_use_only_explicit_authorized_intersection(self):
        payload = {'documents': [{'doc_code': 'A'}, {'doc_code': 'B'}, {'doc_code': 'C'}],
                   'items': [{'id': 'subjects', 'doc_code': 'CASE', 'allowed_document_codes': ['A', 'B', 'FOREIGN']}]}
        item = {'id': 'subjects', 'value': {}, 'reason': '多材料主体', 'verification_status': 'needs_review',
                'evidence_refs': [{'doc_code': 'A', 'text': '中文名'}, {'doc_code': 'B', 'text': '同一注册号'}]}
        result = _normalize('field_resolution', payload, {'items': [item]}, [])
        self.assertIsNone(result['error'])
        self.assertEqual(result['items'][0]['evidence_refs'], item['evidence_refs'])
        for code in ('FOREIGN', 'C', 'CASE'):
            rejected = _normalize('field_resolution', payload, {'items': [{**item, 'evidence_refs': [{'doc_code': code}]}]}, [])
            self.assertEqual(rejected['model_trace'][0]['type'], 'wrong_document_reference')
        del payload['items'][0]['allowed_document_codes']
        rejected = _normalize('field_resolution', payload, {'items': [item]}, [])
        self.assertEqual(rejected['model_trace'][0]['type'], 'wrong_document_reference')

    def test_normalize_preserves_parser_ids_and_decimal_strings(self):
        payload = {
            "parse_run_id": "run-x",
            "documents": [{"source_scope": "doc-1", "text": "金额 100.00"}],
            "items": [{"id": "doc-1:amount", "value": "100.00"}, {"id": "doc-2:currency"}],
        }
        result = _normalize("field_resolution", payload, {
            "items": [{"id": "doc-1:amount", "value": "100.00", "verification_status": "verified", "reason": "原文"}],
            "model_trace": [{"model": "deepseek-v4.1-flash"}],
        }, [])
        self.assertEqual([item["id"] for item in result["items"]], ["doc-1:amount", "doc-2:currency"])
        self.assertEqual(result["items"][0]["value"], "100.00")
        self.assertEqual(result["items"][0]["value_origin"], "ai")
        self.assertEqual(result["items"][1]["verification_status"], "needs_review")
        self.assertIn("doc-2:currency", result["error"])

    def test_rule_status_is_restricted_and_missing_items_are_needs_review(self):
        payload = {"task_version": "v1", "items": [{"id": "R-1"}, {"id": "R-2"}]}
        result = _normalize("rule_review", payload, {"items": [{"id": "R-1", "status": "invented"}]}, [])
        self.assertEqual(result["items"][0]["status"], "needs_review")
        self.assertEqual(result["items"][1]["status"], "needs_review")

    def test_field_refs_and_definition_decimal_contract(self):
        payload = {"items": [{"id": "DOC:amount", "definition": {"data_type": "money"}}]}
        item = {"id": "DOC:amount", "value": "123456789123456789.00", "verification_status": "needs_review", "reason": "原文", "evidence_refs": [{"doc_code": "DOC", "page": 2, "text": "金额", "bbox": None}]}
        result = _normalize("field_resolution", payload, {"items": [item]}, [])
        self.assertIsNone(result["error"])
        self.assertEqual(result["items"][0]["evidence_refs"], item["evidence_refs"])
        for refs in (["E1"], [{"doc_code": "OTHER", "text": "错误来源"}]):
            bad = _normalize("field_resolution", payload, {"items": [{**item, "evidence_refs": refs}]}, [])
            self.assertEqual(bad["items"][0]["error"], "invalid_item")
        for data_type in ("money", "decimal"):
            payload["items"][0]["definition"]["data_type"] = data_type
            bad = _normalize("field_resolution", payload, {"items": [{**item, "value": 123.4}]}, [])
            self.assertEqual(bad["items"][0]["error"], "invalid_item")

    def test_upstream_error_preserves_original_value_and_origin(self):
        payload = {"items": [{"id": "DOC:amount", "value": "99.00", "value_origin": "code"}]}
        result = _normalize("field_resolution", payload, {"items": [{"id": "DOC:amount", "value": "10.00", "verification_status": "verified", "reason": "bad", "error": "failed"}]}, [])
        self.assertEqual(result["items"][0]["value"], "99.00")
        self.assertEqual(result["items"][0]["value_origin"], "code")
        self.assertEqual(result["items"][0]["error"], "invalid_item")
        self.assertTrue(result["error"])

    def test_invalid_operation_does_not_call_runtime(self):
        with patch("app.assistant_business.run_business_analysis_async") as execute:
            result = run_business_analysis("chat", {"items": []})
        self.assertEqual(result["error"], "unsupported business operation: chat")
        execute.assert_not_called()


class BusinessTransportTests(unittest.TestCase):
    def test_only_explicit_pre_session_busy_waits_with_same_request(self):
        for status, body, expected_posts in (
                (429, b'{"detail":"Assistant runtime is busy"}', 2),
                (429, b'{"detail":"provider rate limited"}', 1),
                (500, b'{"detail":"unknown error"}', 1)):
            with self.subTest(status=status, body=body):
                posts = []
                async def handler(request):
                    if request.url.path == '/readyz':
                        return httpx.Response(200, json={'status': 'ready', 'configured': True,
                                                       'assistant_protocol': 2})
                    posts.append(request.content)
                    if len(posts) == 1:
                        return httpx.Response(status, content=body)
                    return httpx.Response(200, text='data: '+json.dumps({
                        'event': 'assistant_result', 'structured': {'items': [
                            {'id': 'R1', 'status': 'needs_review', 'reason': 'original gap'}]}})+'\n\n')
                client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
                with patch('app.assistant_business.httpx.AsyncClient', return_value=client), \
                        patch('app.assistant_business.settings.ASSISTANT_RUNTIME_URL', 'http://runtime'), \
                        patch('app.assistant_business.settings.ASSISTANT_RUNTIME_TOKEN', 'unused'), \
                        patch('app.assistant_business.asyncio.sleep') as sleep:
                    result = run_business_analysis('rule_review', {'items': [{'id': 'R1'}]})
                self.assertEqual(len(posts), expected_posts)
                if expected_posts == 2:
                    self.assertEqual(posts[0], posts[1])
                    sleep.assert_awaited_once_with(2)
                    self.assertIsNone(result['error'])
                    self.assertTrue(any(t.get('runtime_event') == 'capacity_wait'
                                        for t in result['model_trace']))
                else:
                    sleep.assert_not_called()
                    self.assertTrue(result['error'])

    def test_rule_receipt_preserves_evidence_without_parsing_final_chat_text(self):
        evidence = [{"doc_code": "SYNTHETIC-DRAW", "page": 1,
                     "text": "Full original quotation dated October 24, 2023.", "bbox": None}]
        result, requests = self.execute("rule_review", {"items": [{"id": "R1"}]}, [
            {"event": "assistant_result", "answer": '{"items":[', "structured": {"items": [
                {"id": "R1", "status": "needs_review", "reason": "缺少授信函，暂无法核对。",
                 "reminder": "补充对应授信函后复核。", "evidence_refs": evidence}]}}
        ])
        self.assertIsNone(result["error"])
        self.assertEqual(result["items"][0]["evidence_refs"], evidence)
        self.assertEqual(result["items"][0]["reason"], "缺少授信函，暂无法核对。")
        instructions = json.loads(requests[-1].content)["instructions"]
        self.assertIn("submit_business_review_result tool", instructions)
        self.assertIn("one or two short sentences", instructions)
        self.assertIn("one short actionable next step", instructions)
        self.assertIn("not truncation limits", instructions)
        self.assertIn("full source quotations", instructions)

    def execute(self, operation, payload, frames, *, model=None):
        requests = []
        async def handler(request):
            requests.append(request)
            if request.url.path == "/readyz":
                return httpx.Response(200, json={"status": "ready", "configured": True, "assistant_protocol": 2, "request_timeout_ms": 120000})
            return httpx.Response(200, text="".join("data: " + json.dumps(frame) + "\n\n" for frame in frames))
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("app.assistant_business.httpx.AsyncClient", return_value=client), patch("app.assistant_business.settings.ASSISTANT_RUNTIME_URL", "http://runtime"), patch("app.assistant_business.settings.ASSISTANT_RUNTIME_TOKEN", "secret"):
            result = run_business_analysis(operation, payload, model=model)
        return result, requests

    def test_rule_model_override_and_complexity_survive_structured_handoff(self):
        item = {"id": "R1", "status": "needs_review", "reason": "Terms need semantic review",
                "review_issue": "complex_reasoning", "risk_level": "medium",
                "risk_reason": "Unresolved scope", "related_fields": [{"doc_id": 1, "field_key": "purpose"}]}
        for model in ("deepseek-v4.1-flash", "glm-5.3"):
            with self.subTest(model=model):
                result, requests = self.execute("rule_review", {"items": [{"id": "R1"}]},
                    [{"event": "assistant_result", "structured": {"items": [item]}}], model=model)
                self.assertIsNone(result["error"])
                self.assertEqual(json.loads(requests[-1].content)["model"], model)
                for key in ("review_issue", "risk_level", "risk_reason", "related_fields"):
                    self.assertEqual(result["items"][0][key], item[key])

    def test_full_payload_bypasses_chat_truncation_and_preserves_amount(self):
        documents = [{"source_scope": str(i), "text": "x" * 20000} for i in range(25)]
        payload = {"parse_run_id": "parse-only", "items": [{"id": "DOC:amount", "data_type": "decimal"}], "documents": documents}
        result, requests = self.execute("field_resolution", payload, [
            {"event": "model_trace", "trace": {"tokens": {"input": 12, "output": 3}}},
            {"event": "assistant_result", "structured": {"items": [{"id": "DOC:amount", "value": "123456789123456789.00", "verification_status": "needs_review", "reason": "原文", "confidence": 0.01}], "model_trace": [{"forged": True}]}}])
        self.assertIsNone(result["error"])
        self.assertEqual(result["items"][0]["value"], "123456789123456789.00")
        self.assertEqual(result["model_trace"], [{"tokens": {"input": 12, "output": 3}}])
        sent = json.loads(requests[-1].content)
        self.assertEqual(sent["business_payload"], payload)
        self.assertEqual(sent["message"], "Execute authorized business analysis")
        self.assertGreater(len(json.dumps(payload)), 400000)
        self.assertLess(len(sent["message"]), 100)
        self.assertEqual(sent["mode"], "business")
        self.assertNotIn("task_id", sent["business_payload"])
        self.assertEqual(requests[-1].extensions['timeout'],
                         dict(connect=5.0, read=None, write=10.0, pool=10.0))

    def test_invalid_item_does_not_drop_valid_rule_or_reminder(self):
        payload = {"task_id": 6, "task_version": 2, "items": [{"id": "R1"}, {"id": "R2"}]}
        result, _ = self.execute("rule_review", payload, [{"event": "assistant_result", "answer": json.dumps({"items": [
            {"id": "R1", "status": "pass", "reason": "满足", "reminder": "查原件", "confidence": None},
            {"id": "R2", "status": "invented", "reason": "bad"}]})}])
        self.assertEqual(result["items"][0]["status"], "pass")
        self.assertEqual(result["items"][0]["reminder"], "查原件")
        self.assertEqual(result["items"][1]["error"], "invalid_item")

    def test_grouped_rule_contract_preserves_existing_judgment_rules_and_subrule_results(self):
        assessments = [
            {"seq": 1, "status": "pass", "reason": "合成事实满足", "evidence_refs": []},
            {"seq": 7, "status": "needs_review", "reason": "适用性缺口", "evidence_refs": []},
        ]
        payload = {"items": [{"id": "GROUP", "rule_result": {
            "source_definition": {"sub_rules": [{"seq": 1}, {"seq": 7}]},
            "source_definition_original": {"sub_rules": [{"seq": 1}, {"seq": 5}, {"seq": 7}]},
            "source_execution_transfers": [{"seq": 5, "finding_id": "OTHER"}],
        }}]}
        result, requests = self.execute("rule_review", payload, [{"event": "assistant_result", "structured": {
            "items": [{"id": "GROUP", "status": "needs_review", "reason": "子项未决",
                       "subrule_results": assessments}]}}])
        sent = json.loads(requests[-1].content)
        instructions = sent["instructions"]
        self.assertIn("the original rule result is a reference, not a required conclusion", instructions)
        self.assertIn("hypothetical exceptions without evidence cannot negate an established violation", instructions)
        self.assertIn("When no violation is established and missing evidence or required external verification prevents a conclusion", instructions)
        self.assertIn("For every rule with rule_result.source_definition.sub_rules", instructions)
        self.assertIn("evaluate every listed subrule", instructions)
        self.assertIn("source_definition_original and mapping rows are audit history", instructions)
        self.assertIn("transferred subrules belong to their designated independent items", instructions)
        self.assertEqual(result["items"][0]["subrule_results"], assessments)
        self.assertEqual(result["items"][0]["status"], "needs_review")
        self.assertIsNone(result["error"])

    def test_fenced_json_and_active_event_loop(self):
        async def run():
            result, _ = self.execute("rule_review", {"items": [{"id": "R1"}]}, [{"event": "assistant_result", "answer": '```json\n{"items":[{"id":"R1","status":"fail","reason":"金额不符"}]}\n```'}])
            return result
        self.assertEqual(asyncio.run(run())["items"][0]["status"], "fail")

    def test_truncated_json_is_error_not_success(self):
        result, _ = self.execute("rule_review", {"items": [{"id": "R1"}]}, [{"event": "assistant_result", "answer": '{"items":['}])
        self.assertTrue(result["error"])
        self.assertEqual(result["items"], [])

    def test_invalid_json_keeps_only_safe_diagnostics_and_does_not_retry(self):
        for answer in ('{"items":["PRIVATE_KEY与原文",}',
                       '```json\n{"items":["PRIVATE_KEY与原文",}\n```',
                       'PRIVATE_KEY与原文 {"items":[]}'):
            with self.subTest(fenced=answer.startswith("```")):
                upstream = {"model": "offline-provider", "finish_reason": "stop"}
                result, requests = self.execute("rule_review", {"items": [{"id": "R1"}]}, [
                    {"event": "model_trace", "trace": upstream},
                    {"event": "assistant_result", "answer": answer, "structured": None},
                ])
                self.assertEqual(result["error"], "business AI execution failed: JSONDecodeError")
                self.assertEqual(result["items"], [])
                self.assertEqual([r.url.path for r in requests], ["/readyz", "/runs"])
                self.assertEqual(result["model_trace"][0], upstream)
                trace = result["model_trace"][1]
                self.assertEqual(trace["runtime_event"], "structured_parse_failed")
                self.assertEqual(trace["output_chars"], len(answer))
                self.assertEqual(trace["output_bytes"], len(answer.encode("utf-8")))
                self.assertEqual(trace["output_sha256"], hashlib.sha256(answer.encode("utf-8")).hexdigest())
                self.assertEqual(trace["position_basis"], "json_text")
                text = answer.split("\n", 1)[1].rsplit("```", 1)[0].strip() if answer.startswith("```") else answer
                try:
                    json.loads(text)
                except json.JSONDecodeError as exc:
                    self.assertEqual((trace["json_chars"], trace["position"], trace["line"], trace["column"]),
                                     (len(exc.doc), exc.pos, exc.lineno, exc.colno))
                self.assertNotIn("PRIVATE_KEY", json.dumps(result, ensure_ascii=False))
                self.assertNotIn("原文", json.dumps(result, ensure_ascii=False))

    def test_invalid_structured_envelope_retains_trace_without_text_fallback(self):
        for envelope in ({}, {"items": None}, {"items": "PRIVATE_KEY"}):
            trace = {"finish_reason": "stop"}
            result, requests = self.execute("rule_review", {"items": [{"id": "R1"}]}, [
                {"event": "model_trace", "trace": trace},
                {"event": "assistant_result", "structured": envelope,
                 "answer": '{"items":[{"id":"R1","status":"pass","reason":"must not replace envelope"}]}'},
            ])
            self.assertEqual(result["error"], "business AI execution failed: ValueError")
            self.assertEqual(result["model_trace"], [trace])
            self.assertEqual(result["items"], [])
            self.assertEqual(len(requests), 2)
            self.assertNotIn("PRIVATE_KEY", json.dumps(result))

    def test_partial_valid_result_preserves_independent_success_without_retry(self):
        result, requests = self.execute("rule_review", {"items": [{"id": "OK"}, {"id": "BAD"}]}, [
            {"event": "assistant_result", "structured": {"items": [
                {"id": "OK", "status": "fail", "reason": "violation", "confidence": 0.0,
                 "reminder": "independent pending check"},
                {"id": "BAD", "status": "invented", "reason": "invalid"},
            ]}},
        ])
        self.assertEqual(result["items"][0]["status"], "fail")
        self.assertEqual(result["items"][0]["reminder"], "independent pending check")
        self.assertEqual(result["items"][1]["error"], "invalid_item")
        self.assertEqual(result["error"], "invalid_items:BAD")
        self.assertEqual(len(requests), 2)

    def test_runtime_warning_is_retained_as_safe_trace_when_result_is_missing(self):
        payload = {"items": [{"id": "R1"}]}
        result, _ = self.execute("rule_review", payload, [
            {"event": "warning", "message": "OpenCode agent run did not complete", "error": {
                "event": "session.execution.failed", "type": "provider.invalid-request", "status": 400,
                "reason": "context_limit", "message": "PRIVATE_INPUT", "response": {"body": "SECRET"},
            }},
            {"event": "assistant_result", "answer": None, "structured": None},
        ])
        self.assertEqual(result["error"], "OpenCode runtime returned no structured result")
        self.assertEqual(result["model_trace"], [{
            "runtime_event": "execution_warning", "event": "session.execution.failed",
            "type": "provider.invalid-request", "reason": "context_limit", "status": 400,
        }])
        self.assertNotIn("PRIVATE_INPUT", json.dumps(result))
        self.assertNotIn("SECRET", json.dumps(result))

    def test_runtime_warning_rejects_untrusted_fields_and_keeps_interrupt_reason(self):
        self.assertEqual(_safe_runtime_warning({
            "event": "warning", "error": {"event": "session.execution.interrupted", "type": "interrupted", "reason": "user", "status": 999}
        }), {
            "runtime_event": "execution_warning", "event": "session.execution.interrupted",
            "type": "interrupted", "reason": "user",
        })
        self.assertEqual(_safe_runtime_warning({
            "event": "warning", "error": {"event": "session.execution.interrupted", "type": "unknown", "reason": "shutdown", "status": 200, "raw": "secret"}
        }), {
            "runtime_event": "execution_warning", "event": "session.execution.interrupted",
            "type": "unknown", "reason": "shutdown", "status": 200,
        })
        self.assertIsNone(_safe_runtime_warning({
            "event": "warning", "error": {"event": ["session.execution.failed"], "type": {"name": "provider.invalid-request"}}
        }))
        self.assertEqual(_safe_runtime_warning({
            "event": "warning", "error": {"event": "session.execution.failed", "type": "provider.invalid-request", "reason": ["context_limit"]}
        })["reason"], "unknown")

    def test_compaction_execution_errors_survive_transport_without_private_details(self):
        for error_type in ("compaction.failed", "compaction.unavailable", "compaction.interrupted"):
            with self.subTest(error_type=error_type):
                compact = {"sdk_event": "session.compaction.failed", "source": "compaction", "phase": "failed"}
                result, _ = self.execute("rule_review", {"items": [{"id": "R1"}]}, [
                    {"event": "model_trace", "trace": compact},
                    {"event": "warning", "error": {"event": "session.execution.failed", "type": error_type,
                        "reason": "details_withheld", "message": "PRIVATE_INPUT", "response": "PRIVATE_KEY"}},
                    {"event": "assistant_result", "answer": None, "structured": None},
                ])
                self.assertEqual(result["model_trace"], [compact, {
                    "runtime_event": "execution_warning", "event": "session.execution.failed",
                    "type": error_type, "reason": "details_withheld",
                }])
                self.assertEqual(result["error"], "OpenCode runtime returned no structured result")
                self.assertNotIn("PRIVATE_", json.dumps(result))

    def test_legacy_warning_cannot_recover_failed_or_interrupted_branch(self):
        result, _ = self.execute("rule_review", {"items": [{"id": "R1"}]}, [
            {"event": "warning", "message": "OpenCode agent run did not complete"},
            {"event": "assistant_result", "answer": None, "structured": None},
        ])
        self.assertEqual(result["model_trace"], [])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["error"], "OpenCode runtime returned no structured result")

    def test_eight_rule_context_fixture_is_sent_verbatim(self):
        ids = ("GOODS", "PURPOSE_COVERAGE", "FACILITY", "CURRENCY", "FOL_PURPOSE",
               "GOODS_FOL_PURPOSE", "AMOUNT_REQUIRED", "PAYMENT_COVERAGE")
        # Synthetic transport fixture shaped after the historical eight-row benchmark.
        # Explicit wrapping is required: the original rules/fields/evidence file is not an items envelope.
        context = {"rules": [{"id": key, "rule": "synthetic rule", "clarification": "retain roles"} for key in ids],
            "fields": [{"doc_code": "DOC", "field": "amount", "value": "100.00", "status": "conflict",
                "candidates": [{"value": "101.00"}], "evidence_ids": ["E1"]}],
            "evidence": {"E1": {"page": 2, "bbox": [0.1, 0.2, 0.3, 0.4], "text": "x" * 20000}}}
        payload = {"items": [{"id": key} for key in ids], "context": context}
        result, requests = self.execute("rule_review", payload, [{"event": "assistant_result", "structured": {
            "items": [{"id": key, "status": "needs_review", "reason": "fixture"} for key in ids]}}])
        self.assertEqual(json.loads(requests[-1].content)["business_payload"], payload)
        self.assertEqual([item["id"] for item in result["items"]], list(ids))
        self.assertIsNone(result["error"])

    def test_rule_review_keeps_all_four_states_and_context_with_compaction_trace(self):
        states = ("pass", "fail", "needs_review", "not_applicable")
        payload = {"task_version": "offline-only", "documents": [{"doc_code": "DOC", "fields": {
            "amount": "100.00"}, "sources": {"amount": {"page": 2, "bbox": None}},
            "machine_fields": {"amount": {"candidates": [{"normalized_value": "101.00"}]}}}],
            "rules": [{"rule_id": state, "source_definition": {"text": "synthetic rule"}} for state in states],
            "items": [{"id": state} for state in states]}
        trace = {"sdk_event": "session.compaction.ended", "source": "compaction", "phase": "completed"}
        result, requests = self.execute("rule_review", payload, [
            {"event": "model_trace", "trace": trace},
            {"event": "assistant_result", "structured": {"items": [{"id": state, "status": state,
                "reason": "offline synthetic result", "confidence": 0.0, "reminder": "retain separately",
                "evidence_refs": [{"doc_code": "DOC", "page": 2, "bbox": None}]} for state in states]}},
        ])
        self.assertEqual(json.loads(requests[-1].content)["business_payload"], payload)
        self.assertEqual([item["status"] for item in result["items"]], list(states))
        self.assertTrue(all(item["confidence"] == 0.0 and item["reminder"] == "retain separately" for item in result["items"]))
        self.assertIsNone(result["error"])
        self.assertEqual(result["model_trace"], [trace])

    def test_rule_prompt_separates_applicability_from_missing_external_verification(self):
        # Exercise the real adapter seam with generic rules, not case-specific conclusions.
        payload = {"items": [{"id": "external-check"}, {"id": "excluded-scope"}],
            "rules": [{"id": "external-check", "raw_status": "skip", "external_result": None},
                      {"id": "excluded-scope", "scope": "documented exclusion"}]}
        result, requests = self.execute("rule_review", payload, [{"event": "assistant_result", "structured": {
            "items": [{"id": "external-check", "status": "needs_review", "reason": "required verification pending"},
                      {"id": "excluded-scope", "status": "not_applicable", "reason": "rule explicitly excludes this scope"}]}}])
        sent = json.loads(requests[-1].content)
        self.assertEqual(sent["business_payload"], payload)
        self.assertIn("the original rule result is a reference, not a required conclusion", sent["instructions"])
        self.assertIn("explicit rule-and-fact basis for inapplicability", sent["instructions"])
        self.assertIn("needs_review, not not_applicable", sent["instructions"])
        self.assertIn("body text of the current group's relevant documents", sent["instructions"])
        self.assertIn("An NA or blank reference in one document does not establish", sent["instructions"])
        self.assertIn("different document types need not share their own identifiers", sent["instructions"])
        self.assertIn("Unread or unavailable relevant text is not evidence", sent["instructions"])
        self.assertIn("do not hide hard contradictions or invent evidence", sent["instructions"])
        self.assertEqual([item["status"] for item in result["items"]], ["needs_review", "not_applicable"])

    def test_calculation_judgment_instruction_keeps_source_subrules_and_missing_facts(self):
        payload = {"items": [{"id": "calculated-rule"}, {"id": "missing-input"},
                              {"id": "supported-exception"}], "rules": [
            {"id": "calculated-rule", "source_definition": {"subrules": [
                {"seq": 1, "must_do": True, "logic": "compare calculated amount with limit"},
                {"seq": 2, "must_do": True, "logic": "required external verification"}]},
             "calculation": {"amount": "120.00", "limit": "100.00"}, "external_result": None},
            {"id": "missing-input", "source_definition": {"logic": "compare applicable dates"},
             "missing_facts": ["applicable start date"]},
            {"id": "supported-exception", "source_definition": {"logic": "limit unless authorized amendment applies"},
             "evidence": [{"text": "amendment refers to an alternative limit", "page": 2}],
             "missing_facts": ["amendment applicability"]}]}
        result, requests = self.execute("rule_review", payload, [{"event": "assistant_result", "structured": {
            "items": [{"id": "calculated-rule", "status": "fail", "reason": "synthetic calculated violation",
                       "reminder": "independent external check pending"},
                      {"id": "missing-input", "status": "needs_review", "reason": "applicable start date missing"},
                      {"id": "supported-exception", "status": "needs_review", "reason": "amendment applicability unresolved"}]}}])
        sent = json.loads(requests[-1].content)
        self.assertEqual(sent["business_payload"], payload)
        self.assertIn("Apply calculated results to the initial judgment according to the source rule", sent["instructions"])
        self.assertIn("hypothetical exceptions without evidence cannot negate an established violation", sent["instructions"])
        self.assertIn("identify the specific missing facts", sent["instructions"])
        self.assertIn("For a rule requiring all mandatory conditions", sent["instructions"])
        self.assertIn("other pending checks belong in reminder and cannot erase that violation", sent["instructions"])
        self.assertIn("When no violation is established", sent["instructions"])
        self.assertEqual([item["status"] for item in result["items"]], ["fail", "needs_review", "needs_review"])
        self.assertEqual(result["items"][0]["reminder"], "independent external check pending")
        self.assertIsNone(result["error"])


if __name__ == "__main__":
    unittest.main()
