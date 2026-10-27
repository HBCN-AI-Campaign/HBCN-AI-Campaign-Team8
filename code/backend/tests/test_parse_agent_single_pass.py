"""Single-pass parsing guarantees, asserted on the post-refactor pipeline.

The pre-refactor ``app.parse_agent`` internals (``_find_with_source``,
``_from_ocr_field``, ``_ocr_detailed``, ``_ocr_extract``) were replaced by the
``app.parsing`` pipeline. These cases keep the original assertions - unlocated
fields are never trusted, a document is OCR'd once and its blocks feed field
evidence, and an OCR failure never leaks a provider body or a local path - and
point them at the new public surface.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.normalization import normalize
from app.parsing.pipeline import ParsingPipeline, resolve, validate_candidate
from app.parsing.providers import PaddleHttpProvider
from app.parsing.registry import A


def page(number=1, text="100.00"):
    return Page(number, 1000, 1000, b"png",
                [Block(f"p{number}b0", text, [.1, .2, .5, .25], .99, "paddle_http")])


def amount(ids=None, value="100.00", raw="100.00", state="clear"):
    return dict(key="amount", value=value, raw_value=raw, visual_state=state,
                block_ids=["p1b0"] if ids is None else ids)


class UnlocatedEvidenceTests(unittest.TestCase):
    def test_fields_without_matching_text_blocks_do_not_get_high_confidence(self):
        # A provider value that cites no block is never trusted with a score.
        no_evidence = validate_candidate(amount(ids=[]), A, [page()], "ocr_semantic")
        self.assertIn("EVIDENCE_MISSING_OR_UNKNOWN", no_evidence["issues"])
        self.assertIsNone(no_evidence["source"])
        resolved = resolve(A, [no_evidence])
        self.assertEqual(resolved["confidence"], 0.0)
        self.assertIsNone(resolved["value"])

        # A cited id the page does not contain is equally unlocated.
        unknown = validate_candidate(amount(ids=["p9b9"]), A, [page()], "ocr_semantic")
        self.assertIn("EVIDENCE_MISSING_OR_UNKNOWN", unknown["issues"])
        self.assertIsNone(unknown["source"])
        self.assertEqual(resolve(A, [unknown])["confidence"], 0.0)


class SinglePassOcrTests(unittest.TestCase):
    def test_document_ocr_runs_once_and_blocks_feed_field_source(self):
        calls = []

        class OCR:
            def analyze(self, p):
                calls.append(p.number)
                return p.blocks

        class Model:
            def extract(self, pages, tcode, specs, *, visual):
                return [amount()]

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "payment.pdf"
            path.write_bytes(b"test")
            with patch("app.parsing.pipeline.prepare", return_value=[page()]):
                doc = ParsingPipeline(ParserSettings(), ocr=OCR(), semantic=Model()).parse_document(
                    path, "payment.pdf", type_code="PAYMENT_INSTRUCTION")

        self.assertEqual(calls, [1])  # one OCR pass, reused by text and vision stages
        field = next(f for f in doc["fields"] if f["key"] == "amount")
        self.assertEqual(field["value"], normalize("100.00", "money"))
        self.assertEqual(field["source"], dict(page=1, bbox=[.1, .2, .5, .25]))


class OcrErrorLeakTests(unittest.TestCase):
    def test_ocr_error_logs_exclude_response_body_and_local_path(self):
        with tempfile.TemporaryDirectory(prefix="private-ocr-log-") as directory:
            local_path = Path(directory) / "sensitive-document.pdf"
            response_body = f"private OCR response with customer data at {local_path}"
            settings = ParserSettings(ocr_base_url="http://127.0.0.1:7888")

            def assert_opaque(raised):
                message = str(raised.exception)
                self.assertEqual(message, "OCR_REQUEST_FAILED")
                self.assertNotIn(response_body, message)
                self.assertNotIn(str(local_path), message)

            # 500 whose body embeds a local path.
            with httpx.Client(transport=httpx.MockTransport(
                    lambda request: httpx.Response(500, text=response_body))) as client:
                with self.assertRaises(ParseError) as raised:
                    PaddleHttpProvider(settings, client).analyze(page())
            assert_opaque(raised)

            # Transport failure carrying the same sensitive text.
            def boom(request):
                raise httpx.ConnectError(response_body)
            with httpx.Client(transport=httpx.MockTransport(boom)) as client:
                with self.assertRaises(ParseError) as raised:
                    PaddleHttpProvider(settings, client).analyze(page())
            assert_opaque(raised)

    def test_ocr_failure_report_carries_only_the_code(self):
        class OCR:
            def analyze(self, p):
                raise ParseError("OCR_REQUEST_FAILED")

        class Model:
            def extract(self, pages, tcode, specs, *, visual):
                return [amount()]

        with tempfile.TemporaryDirectory(prefix="private-ocr-log-") as directory:
            path = Path(directory) / "sensitive-document.pdf"
            path.write_bytes(b"test")
            with patch("app.parsing.pipeline.prepare", return_value=[page()]):
                doc = ParsingPipeline(ParserSettings(), ocr=OCR(), semantic=Model()).parse_document(
                    path, "sensitive-document.pdf", type_code="PAYMENT_INSTRUCTION")

        self.assertEqual(doc["issues"], [{"page": 1, "code": "OCR_REQUEST_FAILED"}])
        self.assertNotIn(str(path), json.dumps(doc, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
