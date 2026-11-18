"""Offline synthetic proof using the actual TypeScript RAG-tool/SSE output.

No business materials, database, model, browser or real network are used.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from app.assistant_business import _normalize, run_business_analysis
from app.business_review.c1 import C1Client, Question, _evidence_refs_supported, decide


FIXTURE = Path(__file__).resolve().parents[3] / "docs/integration/evidence/external-citation-receipts-20261103/rag-chain.synthetic.json"
LAW_FIXTURE = Path(__file__).resolve().parents[2] / "assistant-runtime/src/fixtures/pkulaw-chain.synthetic.json"


class ExternalCitationTests(unittest.TestCase):
    def setUp(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertIs(fixture["synthetic"], True)
        self.payload = fixture["payload"]
        self.item = fixture["item"]
        self.request_id = fixture["request_id"]
        self.trace = [event["trace"] for event in fixture["events"]]
        self.receipt = self.trace[-1]
        self.ref = self.item["evidence_refs"][0]

    def normalize(self, trace=None, item=None, request_id=None, **result_extra):
        return _normalize("rule_review", self.payload, {"items": [item or self.item], **result_extra},
                          self.trace if trace is None else trace,
                          request_id=self.request_id if request_id is None else request_id)

    def supported(self, ref=None, result=None):
        return _evidence_refs_supported([self.ref if ref is None else ref], [],
                                        (result or self.normalize())["external_sources"])

    def test_compact_read_exposes_only_receipt_matched_citation_sources_without_rerunning_ai(self):
        from app.business_review.read_projection import display_review
        ref = {**deepcopy(self.ref), 'verification_status': 'verified', 'source_kind': 'external_excerpt'}
        finding = {'finding_id': 'R1', 'status': 'needs_review', 'reason': 'Unchanged finding',
            'evidence_refs': [ref], 'c1_review': {'evidence_refs': [deepcopy(ref)],
                'trace': deepcopy(self.trace), 'subrule_results': [{'evidence_refs': [deepcopy(ref)]}]}}
        before = deepcopy(finding)
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('No AI on reads')):
            result = display_review([finding], {})[0][0]
        self.assertEqual(finding, before)
        self.assertEqual(result['status'], finding['status'])
        self.assertEqual(result['reason'], finding['reason'])
        self.assertNotIn('trace', result['c1_review'])
        from app.business_review.service import run_response
        from app import models
        run = SimpleNamespace(id=1, input_hash='unchanged', findings=[result],
            decision_model={}, advisories={}, created_at=None, reference_sources_projected=True)
        task = SimpleNamespace(task_code='synthetic', status=models.TaskStatus.AI_REVIEWING)
        response = run_response(run, task, current_input_digest='unchanged')
        self.assertIn('retrieval_source', response['findings'][0]['evidence_refs'][0])
        for item in (result, result['c1_review'], result['c1_review']['subrule_results'][0]):
            source = item['evidence_refs'][0]['retrieval_source']
            self.assertEqual(source['tool_name'], 'rag_search')
            self.assertEqual(source['document'], self.receipt['sources'][0]['document'])
            self.assertNotIn('excerpt', source)
        for mutation in ('missing_receipt', 'wrong_quote', 'unverified'):
            bad = deepcopy(finding)
            if mutation == 'missing_receipt':
                bad['c1_review']['trace'] = []
            elif mutation == 'wrong_quote':
                bad['evidence_refs'][0]['text'] = 'Not present in the saved source'
                bad['evidence_refs'][0].pop('quote', None)
            else:
                bad['evidence_refs'][0]['verification_status'] = 'unverified'
            # Model-written display metadata is never proof of tool use.
            bad['evidence_refs'][0]['retrieval_source'] = {'tool_name': 'rag_search'}
            self.assertNotIn('retrieval_source', display_review([bad], {})[0][0]['evidence_refs'][0])
        ordinary = {'finding_id': 'R2', 'evidence_refs': [{'text': 'Original material only'}]}
        self.assertNotIn('retrieval_source', display_review([ordinary], {})[0][0]['evidence_refs'][0])

    def transport(self, payload, items, *, events=None, structured_extra=None):
        """Actual Python SSE client/normalizer, with HTTP replaced in memory."""
        requests = []
        frames = [{"event": "model_trace", "trace": row} for row in (self.trace if events is None else events)]
        frames.append({"event": "assistant_result", "structured": {"items": items, **(structured_extra or {})}})

        async def handler(request):
            requests.append(request)
            if request.url.path == "/readyz":
                return httpx.Response(200, json={"status": "ready", "configured": True,
                                               "assistant_protocol": 2, "request_timeout_ms": 120000})
            return httpx.Response(200, text="".join("data: " + json.dumps(frame) + "\n\n" for frame in frames))

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("app.assistant_business.httpx.AsyncClient", return_value=client), \
                patch("app.assistant_business.settings.ASSISTANT_RUNTIME_URL", "https://synthetic.invalid"), \
                patch("app.assistant_business.settings.ASSISTANT_RUNTIME_TOKEN", "synthetic-token"), \
                patch("app.assistant_business.uuid4", return_value=SimpleNamespace(hex=self.request_id)):
            result = run_business_analysis("rule_review", payload, model="deepseek-v4.1-flash")
        return result, requests

    def c1_result(self, items, state, *, events=None):
        def sdk(operation, payload, *, model):
            self.assertEqual(operation, "rule_review")
            return self.transport(payload, items, events=events)[0]
        with patch("app.business_review.c1.run_business_analysis", side_effect=sdk):
            return decide(json.dumps(state), [Question(item["id"], "Synthetic citation check") for item in items], C1Client())

    def test_typescript_tool_receipt_reaches_python_transport_and_c1_with_trace_preserved(self):
        result, requests = self.transport(self.payload, [self.item])
        self.assertEqual(json.loads(requests[-1].content)["business_request_id"], self.request_id)
        self.assertIsNone(result["error"])
        self.assertEqual(result["model_trace"], self.trace)
        self.assertEqual(result["external_sources"][self.ref["external_source_ref"]], self.receipt["sources"][0])
        self.assertTrue(self.supported(result=result))
        row = self.c1_result([self.item], self.payload)["items"]["R1"]
        self.assertEqual(row["status"], "pass")
        self.assertEqual({key: row["evidence_refs"][0][key] for key in self.ref}, self.ref)
        self.assertEqual(row["evidence_refs"][0]["verification_status"], "verified")
        self.assertEqual(row["evidence_refs"][0]["source_kind"], "external_excerpt")
        self.assertIn(self.receipt, row["trace"])

    def test_grouped_subrules_require_their_own_valid_external_citations(self):
        state = {**self.payload, "rules": [{"rule_id": "R1", "source_definition": {"sub_rules": [{"seq": 1}]}}]}
        item = {**self.item, "subrule_results": [{"seq": 1, "status": "pass", "reason": "Synthetic subrule", "evidence_refs": [deepcopy(self.ref)]}]}
        self.assertEqual(self.c1_result([item], state)["items"]["R1"]["status"], "pass")
        bad = deepcopy(item)
        bad["subrule_results"][0]["evidence_refs"][0]["page"] = 4
        row = self.c1_result([bad], state)["items"]["R1"]
        self.assertEqual(row["status"], bad["status"])
        self.assertEqual(row["subrule_results"][0]["evidence_refs"][0]["verification_status"], "unverified")
        self.assertNotIn("page", row["subrule_results"][0]["evidence_refs"][0])
        self.assertEqual(row["trace"][-1]["analysis_issue"], "unsupported_subrule_evidence")

    def test_model_written_registry_trace_and_urls_cannot_register_sources(self):
        result, _ = self.transport(self.payload, [self.item], events=[], structured_extra={
            "external_sources": {self.ref["external_source_ref"]: self.receipt["sources"][0]},
            "model_trace": self.trace, "external_source_receipts": self.receipt})
        self.assertEqual(result["external_sources"], {})
        self.assertEqual(result["model_trace"], [])
        self.assertFalse(self.supported(result=result))
        self.assertFalse(self.supported({"url": "https://synthetic.invalid/policy", "text": self.ref["text"], "page": 3}))

    def test_request_task_version_and_run_binding_reject_replayed_or_modified_receipts(self):
        for key, value in (("request_id", "0" * 32), ("task_id", 43), ("task_id", True),
                           ("task_version", "old"), ("run_id", "f" * 32), ("schema_version", True)):
            with self.subTest(key=key, value=value):
                trace = deepcopy(self.trace)
                trace[-1][key] = value
                self.assertEqual(self.normalize(trace=trace)["external_sources"], {})
        self.assertEqual(self.normalize(request_id="a" * 32)["external_sources"], {})
        self.assertEqual(_normalize("rule_review", self.payload, {"items": [self.item]}, self.trace)["external_sources"], {})

    def test_unknown_cross_run_wrong_page_and_paraphrased_refs_are_rejected(self):
        for replacement in ({"external_source_ref": "EXT-" + "f" * 32 + "-1"},
                            {"external_source_ref": "unknown"}, {"page": 4}, {"page": None},
                            {"page": True}, {"text": "A signed agreement is required for lending."},
                            {"text": "Lending requires a signed agreement."},
                            {"text": "lending requires ... agreement."}):
            with self.subTest(replacement=replacement):
                self.assertFalse(self.supported({**self.ref, **replacement}))
        no_page = {key: value for key, value in self.ref.items() if key != "page"}
        self.assertFalse(self.supported(no_page))

    def test_external_line_wrap_only_matches_inside_the_same_excerpt_paragraph(self):
        source = deepcopy(self.normalize()['external_sources'][self.ref['external_source_ref']])
        quote = self.ref['text']
        self.assertTrue(self.supported({**self.ref, 'text': quote.replace(' ', '\n')}))
        source['excerpt'] = source['excerpt'].replace(quote, quote[:len(quote) // 2] + '\n\n' + quote[len(quote) // 2:])
        self.assertFalse(_evidence_refs_supported([self.ref], [], {self.ref['external_source_ref']: source}))
        self.assertFalse(self.supported({**self.ref, 'text': quote + ' WRONG'}))

    def test_source_metadata_tampering_full_text_claim_and_fake_bbox_are_rejected(self):
        for replacement in ({"document_id": "invented"}, {"document": "invented"},
                            {"url": "https://invented.invalid"}, {"reader_url": "https://invented.invalid"},
                            {"source_url": "https://invented.invalid"}, {"content_scope": "full_text"},
                            {"is_full_text": True}, {"is_full_text": 0},
                            {"bbox": [0, 0, 1, 1]}, {"doc_code": "LOCAL"}):
            with self.subTest(replacement=replacement):
                self.assertFalse(self.supported({**self.ref, **replacement}))
        self.assertTrue(self.supported({**self.ref, "source_url": "https://synthetic.invalid/policy"}))

    def test_corrupt_source_receipts_or_failed_calls_cannot_supply_citations(self):
        for replacement in ({"text_sha256": "0" * 64}, {"excerpt": "modified body"},
                            {"tool_call_id": "unknown-call"}, {"status": "failed"},
                            {"tool_name": "pkulaw-law-search_search_article"}, {"scope": "other"},
                            {"document_id": ""}, {"page": -1}, {"page": True},
                            {"excerpt_end": 999}, {"excerpt_start": 1}, {"range_unit": "bytes"},
                            {"is_full_text": True}, {"truncated": "false"}):
            with self.subTest(replacement=replacement):
                trace = deepcopy(self.trace)
                trace[-1]["sources"][0].update(replacement)
                self.assertEqual(self.normalize(trace=trace)["external_sources"], {})
        trace = deepcopy(self.trace)
        trace[-1]["lookups"][0]["status"] = "failed"
        self.assertEqual(self.normalize(trace=trace)["external_sources"], {})

    def test_duplicate_ids_and_multiple_envelopes_are_ambiguous(self):
        trace = deepcopy(self.trace)
        trace[-1]["sources"].append(deepcopy(trace[-1]["sources"][0]))
        self.assertEqual(self.normalize(trace=trace)["external_sources"], {})
        self.assertEqual(self.normalize(trace=[*self.trace, self.receipt])["external_sources"], {})

    def test_incomplete_receipt_cannot_crash_citation_checks_or_supply_a_source(self):
        for key in ("page", "excerpt", "document", "document_id", "tool_call_id", "text_sha256"):
            with self.subTest(key=key):
                trace = deepcopy(self.trace)
                del trace[-1]["sources"][0][key]
                result = self.normalize(trace=trace)
                self.assertEqual(result["external_sources"], {})
                self.assertFalse(self.supported(result=result))

    def test_null_page_receipt_is_valid_only_when_citation_explicitly_uses_null(self):
        trace = deepcopy(self.trace)
        trace[-1]["sources"][0]["page"] = None
        result = self.normalize(trace=trace)
        self.assertTrue(self.supported({**self.ref, "page": None}, result=result))
        self.assertFalse(self.supported(result=result))

    def test_unicode_excerpt_range_and_hash_use_the_exact_same_text(self):
        trace = deepcopy(self.trace)
        source = trace[-1]["sources"][0]
        source.update(excerpt="😀合成条款", excerpt_end=5,
                      text_sha256=hashlib.sha256("😀合成条款".encode()).hexdigest())
        result = self.normalize(trace=trace)
        self.assertTrue(self.supported({**self.ref, "text": "😀合成条款"}, result=result))

    def test_external_failure_does_not_erase_independent_material_rule(self):
        local_ref = {"doc_code": "SYNTHETIC-DOC", "page": 1, "text": "Signed synthetic agreement."}
        local_item = {"id": "R2", "status": "pass", "reason": "Synthetic local citation", "evidence_refs": [local_ref]}
        state = {**self.payload, "items": [{"id": "R1"}, {"id": "R2"}], "documents": [
            {"doc_code": "SYNTHETIC-DOC", "sources": {"agreement": {**local_ref, "block_id": "synthetic-p1b1"}}}]}
        trace = deepcopy(self.trace)
        trace[-1]["sources"] = []
        trace[-1]["lookups"] = [{"tool_name": "rag_search", "tool_call_id": "failed", "status": "failed", "reason": "rag_http_error", "status_code": 503}]
        rows = self.c1_result([self.item, local_item], state, events=trace)["items"]
        self.assertEqual(rows["R1"]["status"], self.item["status"])
        self.assertEqual(rows["R1"]["evidence_refs"][0]["verification_status"], "unverified")
        self.assertNotIn("page", rows["R1"]["evidence_refs"][0])
        self.assertNotIn("service_error", rows["R1"])
        self.assertEqual(rows["R1"]["trace"][-1]["analysis_issue"], "unsupported_evidence")
        self.assertEqual(rows["R2"]["status"], "pass")
        self.assertEqual(rows["R2"]["evidence_refs"][0]["verification_status"], "verified")
        self.assertIn(trace[-1], rows["R2"]["trace"])

    def test_receipt_validation_does_not_mutate_model_result_or_original_trace(self):
        original_trace, original_item = deepcopy(self.trace), deepcopy(self.item)
        result = self.normalize()
        self.assertTrue(self.supported(result=result))
        self.assertEqual(self.trace, original_trace)
        self.assertEqual(self.item, original_item)

    def law_receipt(self, tool="pkulaw-law-search_search_article"):
        """Synthetic reviewed provider shape; no real legal claim or service call."""
        trace = deepcopy(self.trace)
        source = trace[-1]["sources"][0]
        text = "😀合成法条，仅用于离线契约，不是业务法规。"
        metadata = dict(gid="synthetic-law-id", title="合成法规", doc_no="合成文号",
                        timeliness="provider-unverified", effectiveness="synthetic",
                        issue_department="synthetic", issue_date="", implementation_date="", lib="chl")
        source.update(tool_name=tool, scope="law", source_type="pkulaw", provider_metadata=metadata,
                      document_id="pkulaw:" + metadata["gid"], document=metadata["title"], page=None,
                      source_url="https://pkulaw.com/chl/synthetic.html", reader_url=None,
                      excerpt=text, excerpt_end=len(text), truncated=False,
                      text_sha256=hashlib.sha256(text.encode()).hexdigest())
        trace[-1]["lookups"][0]["tool_name"] = tool
        ref = {"external_source_ref": source["source_ref"], "page": None, "text": text}
        return trace, ref

    def test_saved_law_receipt_is_displayed_as_law_and_never_as_rag(self):
        from app.business_review.read_projection import display_review
        trace, ref = self.law_receipt()
        finding = {'evidence_refs': [{**ref, 'verification_status': 'verified', 'source_kind': 'external_excerpt'}],
                   'c1_review': {'trace': trace}}
        source = display_review([finding], {})[0][0]['evidence_refs'][0]['retrieval_source']
        self.assertEqual(source['source_type'], 'pkulaw')
        self.assertEqual(source['tool_name'], 'pkulaw-law-search_search_article')
        self.assertEqual(source['document'], '合成法规')
        self.assertEqual(source['source_url'], 'https://pkulaw.com/chl/synthetic.html')

    def test_law_search_and_article_receipts_reach_sse_and_c1_as_external_excerpts(self):
        for tool in ("pkulaw-law-search_search_article", "pkulaw-law-search_get_article",
                     "pkulaw-law-search_search_laws", "pkulaw-law-search_search_law_articles"):
            with self.subTest(tool=tool):
                trace, ref = self.law_receipt(tool)
                item = {**self.item, "evidence_refs": [ref]}
                result, _ = self.transport(self.payload, [item], events=trace)
                source = result["external_sources"][ref["external_source_ref"]]
                self.assertEqual(source, trace[-1]["sources"][0])
                self.assertTrue(self.supported(ref, result))
                row = self.c1_result([item], self.payload, events=trace)["items"][item["id"]]
                self.assertEqual(row["status"], item["status"])
                self.assertEqual(row["evidence_refs"][0]["verification_status"], "verified")
                self.assertEqual(row["evidence_refs"][0]["source_kind"], "external_excerpt")
                self.assertIs(source["is_full_text"], False)

    def test_actual_typescript_law_hook_fixture_reaches_python_and_matches_model_delivery(self):
        fixture = json.loads(LAW_FIXTURE.read_text(encoding="utf-8"))
        self.assertIs(fixture["synthetic"], True)
        self.payload, self.item, self.request_id = fixture["payload"], fixture["item"], fixture["request_id"]
        self.trace = [event["trace"] for event in fixture["events"] if event["event"] == "model_trace"]
        self.receipt = next(row for row in self.trace if row.get("runtime_event") == "external_source_receipts")
        self.ref = self.item["evidence_refs"][0]
        visible = json.loads(fixture["tool_result"]["content"][-1]["text"])["external_source_receipts"]
        source = self.receipt["sources"][0]
        self.assertEqual(visible["sources"][0]["external_source_ref"], source["source_ref"])
        self.assertEqual(visible["sources"][0]["excerpt"], fixture["provider_result"]["result"][0]["article"])
        result, _ = self.transport(self.payload, [self.item])
        self.assertEqual(result["external_sources"][source["source_ref"]], source)
        self.assertTrue(self.supported(result=result))
        row = self.c1_result([self.item], self.payload)["items"][self.item["id"]]
        self.assertEqual(row["status"], "needs_review")
        self.assertEqual(row["evidence_refs"][0]["verification_status"], "verified")
        self.assertEqual(row["evidence_refs"][0]["source_kind"], "external_excerpt")
        self.assertIn(self.receipt, row["trace"])

    def test_law_receipt_requires_its_own_tool_call_scope_identity_and_provider_metadata(self):
        for replacement in ({"scope": "business_rules"}, {"source_type": "rag"}, {"page": 1},
                            {"document_id": "pkulaw:wrong"}, {"document": "wrong"},
                            {"provider_metadata": {}}, {"provider_metadata": {"gid": "invented"}},
                            {"source_url": "https://pkulaw.com.evil.invalid/law"},
                            {"source_url": "https://user:pass@pkulaw.com/law"},
                            {"source_url": "http://pkulaw.com/law"},
                            {"reader_url": "https://pkulaw.com:1234/law"}):
            with self.subTest(replacement=replacement):
                trace, _ = self.law_receipt()
                trace[-1]["sources"][0].update(replacement)
                self.assertEqual(self.normalize(trace=trace)["external_sources"], {})
        for wrong_tool in ("rag_search", "pkulaw-law-search_get_article", "unknown"):
            with self.subTest(lookup_tool=wrong_tool):
                trace, _ = self.law_receipt()
                trace[-1]["lookups"][0]["tool_name"] = wrong_tool
                self.assertEqual(self.normalize(trace=trace)["external_sources"], {})

    def test_law_article_is_not_full_law_and_missing_url_does_not_invent_one(self):
        trace, ref = self.law_receipt("pkulaw-law-search_get_article")
        trace[-1]["sources"][0]["source_url"] = None
        result = self.normalize(trace=trace, item={**self.item, "evidence_refs": [ref]})
        self.assertTrue(self.supported(ref, result))
        self.assertIsNone(result["external_sources"][ref["external_source_ref"]]["source_url"])
        for change in ({"is_full_text": True}, {"page": 1}, {"text": "合成的模型解释"},
                       {"source_url": "https://pkulaw.com/invented"}, {"bbox": [0, 0, 1, 1]}):
            with self.subTest(change=change):
                self.assertFalse(self.supported({**ref, **change}, result))

    def test_law_failure_keeps_lookup_trace_and_cannot_register_model_written_sources(self):
        trace, ref = self.law_receipt()
        trace[-1]["sources"] = []
        trace[-1]["lookups"][0].update(status="failed", reason="tool_error")
        result = self.normalize(trace=trace, external_sources={ref["external_source_ref"]: self.receipt["sources"][0]})
        self.assertEqual(result["external_sources"], {})
        self.assertEqual(result["model_trace"], trace)
