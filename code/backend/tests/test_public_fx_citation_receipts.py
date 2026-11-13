"""Synthetic public-FX receipt contracts; no live rates, model, DB or network."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from app.assistant_business import _normalize, run_business_analysis
from app.business_review.c1 import C1Client, Question, _evidence_refs_supported, decide


class PublicFxCitationTests(unittest.TestCase):
    def setUp(self):
        self.request_id = "a" * 32
        self.run_id = "b" * 32
        self.payload = {"task_id": None, "task_version": "synthetic-fx-only",
                        "items": [{"id": "R08S02", "definition": "Synthetic source contract only"}]}
        metadata = {
            "rate_type": "public_reference", "rate_date": "2026-11-11",
            "requested_business_date": "2026-11-11", "base_currency": "USD",
            "quote_currency": "CNY", "base_units": "1", "quote_units": "7.1234",
            "source_pair": "USD/CNY", "source_sha256": "c" * 64,
            "retrieved_at": "2026-11-13T01:00:00.000Z",
            "source_locator": "records[0].values[1] with data.head[1]",
            "scope_note": "公开中间价参考；非本笔银行适用价、主体对应或可用余额证明。",
        }
        self.source = {"source_ref": f"EXT-{self.run_id}-1", "tool_name": "read_public_fx_reference",
                       "tool_call_id": "synthetic-fx-call", "status": "completed", "scope": "public_fx",
                       "source_type": "cfets_public_reference", "page": None,
                       "provider_metadata": metadata, "content_scope": "excerpt", "is_full_text": False,
                       "excerpt_start": 0, "range_unit": "unicode_codepoints", "truncated": False}
        self.refresh(self.source)
        self.trace = [{"runtime_event": "external_source_receipts", "schema_version": 1,
                       "request_id": self.request_id, "run_id": self.run_id,
                       "task_id": None, "task_version": self.payload["task_version"],
                       "sources": [self.source], "lookups": [{"tool_name": "read_public_fx_reference",
                           "tool_call_id": "synthetic-fx-call", "status": "completed"}]}]
        self.ref = {"external_source_ref": self.source["source_ref"], "page": None,
                    "text": self.source["excerpt"]}
        self.item = {"id": "R08S02", "status": "needs_review", "confidence": 0.8,
                     "reason": "Synthetic public reference does not establish available balance.",
                     "reminder": "Synthetic bank price scope remains separate.", "risk_level": "medium",
                     "risk_reason": "Synthetic unresolved scope.", "evidence_refs": [self.ref]}

    @staticmethod
    def refresh(source):
        metadata = source["provider_metadata"]
        day, pair = metadata["rate_date"], metadata["source_pair"]
        url = ("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew"
               f"?startDate={day}&endDate={day}&currency=&pageNum=1&pageSize=10")
        text = (f"CFETS人民币汇率中间价 {day}：{metadata['base_units']} {metadata['base_currency']} = "
                f"{metadata['quote_units']} {metadata['quote_currency']}。{metadata['scope_note']}")
        source.update(source_url=url, reader_url=url, document_id=f"cfets:{day}:{pair}",
                      document=f"CFETS人民币汇率中间价 {day} {pair}", excerpt=text,
                      excerpt_end=len(text), text_sha256=hashlib.sha256(text.encode()).hexdigest())

    def normalize(self, trace=None, **extra):
        return _normalize("rule_review", self.payload, {"items": [self.item], **extra},
                          self.trace if trace is None else trace, request_id=self.request_id)

    def test_synthetic_tool_sse_reaches_normal_adapter_and_c1_without_changing_business_result(self):
        requests = []

        async def handler(request):
            requests.append(request)
            if request.url.path == "/readyz":
                return httpx.Response(200, json={"status": "ready", "configured": True, "assistant_protocol": 2,
                                               "request_timeout_ms": 120000})
            frames = [{"event": "model_trace", "trace": row} for row in self.trace]
            frames.append({"event": "assistant_result", "structured": {"items": [self.item]}})
            return httpx.Response(200, text="".join("data: " + json.dumps(row) + "\n\n" for row in frames))

        def sdk(operation, payload, *, model):
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch("app.assistant_business.httpx.AsyncClient", return_value=client), \
                    patch("app.assistant_business.settings.ASSISTANT_RUNTIME_URL", "https://synthetic.invalid"), \
                    patch("app.assistant_business.settings.ASSISTANT_RUNTIME_TOKEN", "synthetic-token"), \
                    patch("app.assistant_business.uuid4", return_value=SimpleNamespace(hex=self.request_id)):
                return run_business_analysis(operation, payload, model=model)

        with patch("app.business_review.c1.run_business_analysis", side_effect=sdk):
            result = decide(json.dumps(self.payload), [Question("R08S02", self.payload["items"][0]["definition"])],
                            C1Client(review_model="deepseek-v4.1-flash", allow_escalation=False))
        row = result["items"]["R08S02"]
        for key in ("status", "reason", "confidence", "risk_level", "risk_reason"):
            self.assertEqual(row[key], self.item[key])
        self.assertEqual(row["reminder"], [self.item["reminder"]])
        self.assertEqual(row["evidence_refs"][0]["verification_status"], "verified")
        self.assertEqual(row["evidence_refs"][0]["source_kind"], "external_excerpt")
        self.assertIn(self.trace[0], row["trace"])
        self.assertNotIn("analysis_diagnostics", row)
        self.assertEqual(json.loads(requests[-1].content)["business_request_id"], self.request_id)
        self.assertEqual([r.url.path for r in requests], ["/readyz", "/runs"])

    def test_units_and_cny_direction_remain_source_facts(self):
        for pair, base, quote, units in (("100JPY/CNY", "JPY", "CNY", "100"),
                                          ("CNY/KRW", "CNY", "KRW", "1")):
            with self.subTest(pair=pair):
                trace = deepcopy(self.trace)
                source = trace[0]["sources"][0]
                source["provider_metadata"].update(source_pair=pair, base_currency=base,
                                                   quote_currency=quote, base_units=units)
                self.refresh(source)
                self.assertEqual(list(self.normalize(trace)["external_sources"]), [source["source_ref"]])

    def test_mismatched_date_or_invalid_decimal_direction_is_not_an_accepted_source(self):
        cases = [("requested_business_date", "2026-11-12"), ("rate_date", "2026-02-30"),
                 ("rate_date", "20261111"), ("rate_type", "bank_deal"), ("base_units", "100"),
                 ("base_units", 1), ("quote_units", "0"), ("quote_units", "-1"),
                 ("quote_units", "NaN"), ("quote_units", "Infinity"), ("quote_units", "1e-3"),
                 ("source_pair", "EUR/USD"), ("source_pair", "CNY/CNY"),
                 ("base_currency", "CNY"), ("scope_note", "bank-approved")]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                trace = deepcopy(self.trace)
                source = trace[0]["sources"][0]
                source["provider_metadata"][key] = value
                self.refresh(source)
                self.assertEqual(self.normalize(trace)["external_sources"], {})

    def test_fixed_source_identity_cannot_be_replaced_by_url_or_document_claims(self):
        for key, value in (("source_url", "https://other.invalid/"), ("reader_url", None),
                           ("source_url", self.source["source_url"] + "&other=1"),
                           ("document_id", "cfets:2026-11-12:USD/CNY"),
                           ("document", "Bank execution price"), ("page", 1),
                           ("source_type", "pkulaw"), ("scope", "business_rules")):
            with self.subTest(key=key):
                trace = deepcopy(self.trace)
                trace[0]["sources"][0][key] = value
                self.assertEqual(self.normalize(trace)["external_sources"], {})

    def test_metadata_has_realistic_timestamp_hash_and_matching_record_locator(self):
        for key, value in (("retrieved_at", "not-a-time"), ("retrieved_at", "2026-11-13T01:00:00"),
                           ("source_sha256", "not-a-hash"), ("source_locator", "records[0]"),
                           ("source_locator", "records[0].values[1] with data.head[2]")):
            with self.subTest(key=key, value=value):
                trace = deepcopy(self.trace)
                source = trace[0]["sources"][0]
                source["provider_metadata"][key] = value
                self.refresh(source)
                self.assertEqual(self.normalize(trace)["external_sources"], {})
        trace = deepcopy(self.trace)
        trace[0]["sources"][0]["provider_metadata"]["quote_units"] = "8"
        self.assertEqual(self.normalize(trace)["external_sources"], {})

    def test_existing_request_call_and_integrity_binding_still_apply(self):
        for where, key, value in (("envelope", "request_id", "d" * 32),
                                  ("envelope", "task_version", "different"),
                                  ("envelope", "run_id", "e" * 32),
                                  ("lookup", "status", "failed"),
                                  ("source", "tool_call_id", "unknown"),
                                  ("source", "text_sha256", "0" * 64),
                                  ("source", "excerpt_end", 1)):
            with self.subTest(where=where, key=key):
                trace = deepcopy(self.trace)
                target = trace[0] if where == "envelope" else trace[0]["lookups" if where == "lookup" else "sources"][0]
                target[key] = value
                self.assertEqual(self.normalize(trace)["external_sources"], {})

    def test_model_written_source_registry_cannot_supply_fx_evidence(self):
        result = self.normalize([], external_sources={self.source["source_ref"]: self.source},
                                external_source_receipts=self.trace[0], model_trace=self.trace)
        self.assertEqual(result["external_sources"], {})

    def test_citation_needs_exact_excerpt_and_explicit_null_page(self):
        sources = self.normalize()["external_sources"]
        self.assertTrue(_evidence_refs_supported([self.ref], [], sources))
        for replacement in ({"page": 1}, {"text": "Public rate guarantees a sufficient balance."},
                            {"doc_code": "FACILITY_LETTER-01"}, {"source_url": "https://other.invalid"}):
            self.assertFalse(_evidence_refs_supported([{**self.ref, **replacement}], [], sources))
        self.assertFalse(_evidence_refs_supported([{k: v for k, v in self.ref.items() if k != "page"}], [], sources))


if __name__ == "__main__":
    unittest.main()
