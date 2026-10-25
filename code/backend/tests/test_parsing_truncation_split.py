"""A chunk whose model output hits the token budget is split, not dropped.

The 45-page facility letter truncated a mapping chunk, which lost every field on those pages and
demoted the whole document. Splitting the chunk keeps those pages as separate, bounded calls; a
single page that still truncates stays an explicit error rather than becoming a silent gap.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.pipeline import ParsingPipeline


def page(number):
    return Page(number, 1000, 1000, b"png",
                [Block(f"p{number}b0", "123,456.78", [.1, .2, .5, .25], .99, "paddle_http")])


class OCR:
    def analyze(self, page):
        return page.blocks


class Model:
    """Truncates whenever a call carries more pages than the configured limit."""

    def __init__(self, truncate_text_at=99, truncate_vision_at=99, calls=None):
        self.truncate_text_at = truncate_text_at
        self.truncate_vision_at = truncate_vision_at
        self.calls = calls if calls is not None else []

    def extract(self, pages, tcode, specs, *, visual):
        self.calls.append((visual, [p.number for p in pages]))
        limit = self.truncate_vision_at if visual else self.truncate_text_at
        if len(pages) > limit:
            raise ParseError("SEMANTIC_OUTPUT_TRUNCATED")
        if visual:
            return []
        page = pages[0]
        return [dict(key="amount", value="123456.78", raw_value="123,456.78",
                     block_ids=[page.blocks[0].id], visual_state="clear")]


def parse(model, pages):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "payment.pdf"
        path.write_bytes(b"test")
        with patch("app.parsing.pipeline.prepare", return_value=pages):
            return ParsingPipeline(ParserSettings(), ocr=OCR(), semantic=model).parse_document(
                path, "payment.pdf", type_code="PAYMENT_INSTRUCTION")


def issue_codes(doc):
    return [issue["code"] for issue in doc["issues"]]


def amount_candidates(doc):
    return next(d for d in doc["field_diagnostics"] if d["key"] == "amount")["candidate_count"]


class TruncatedChunkSplitTests(unittest.TestCase):
    def test_truncated_mapping_chunk_is_split_and_its_pages_are_kept(self):
        model = Model(truncate_text_at=1)
        doc = parse(model, [page(1), page(2), page(3)])
        self.assertNotIn("SEMANTIC_OUTPUT_TRUNCATED", issue_codes(doc))
        self.assertEqual(amount_candidates(doc), 3)

    def test_truncated_vision_chunk_is_split_too(self):
        model = Model(truncate_vision_at=1)
        doc = parse(model, [page(1), page(2), page(3)])
        self.assertNotIn("SEMANTIC_OUTPUT_TRUNCATED", issue_codes(doc))
        self.assertIn((True, [1]), model.calls)
        self.assertEqual(amount_candidates(doc), 1)

    def test_single_page_truncation_stays_an_explicit_error(self):
        model = Model(truncate_text_at=0)
        doc = parse(model, [page(1), page(2), page(3)])
        self.assertIn("SEMANTIC_OUTPUT_TRUNCATED", issue_codes(doc))
        self.assertEqual(amount_candidates(doc), 0)

    def test_chunk_that_fits_is_not_split(self):
        model = Model()
        doc = parse(model, [page(1), page(2), page(3)])
        self.assertEqual([call for call in model.calls if not call[0]], [(False, [1, 2, 3])])
        self.assertEqual(amount_candidates(doc), 1)


if __name__ == "__main__":
    unittest.main()