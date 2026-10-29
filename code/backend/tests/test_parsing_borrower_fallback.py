"""Borrower is suggested, never invented, and never gates the flow.

The utilization request template does not name the borrowing party, so a missing drawdown borrower
is an expected outcome; the suggestion may come from another document in the same set only when that
document's own value already passed its grounding check.
"""
import unittest
from unittest.mock import patch

from app.parsing.config import ParserSettings
from app.parsing.pipeline import ParsingPipeline
from app.parsing.registry import FIELDS


def field(key, value, status="accepted"):
    return dict(key=key, label=key, value=value, status=status, required=False, data_type="text",
                issues=[], source=None, candidates=[])


def document(filename, type_code, fields):
    return dict(doc_code="", type_code=type_code, type_label=type_code, source_filename=filename,
                pdf_file=None, fields=fields, status="needs_review", issues=[])


def run_parse(by_filename):
    pipeline = ParsingPipeline(ParserSettings(result_cache_enabled=False), ocr=object(), semantic=object())
    with patch("app.parsing.pipeline.file_digest", return_value='0' * 64), \
         patch.object(ParsingPipeline, "parse_document",
                      lambda self, path, filename, pdf_url=None, type_code=None: document(
                          filename, *by_filename[filename])), \
         patch("app.parsing.pipeline.resolve_parse_fields", side_effect=lambda output, **kwargs:
               {**output, 'field_resolution': {'errors': [], 'model_trace': []}}), \
         patch("app.parsing.facility.analyze_facility",
               return_value=dict(status="needs_review", issues=[], borrowers=[], allocations=[],
                                 selected_borrower_id=None, selected_allocation_id=None)):
        return pipeline.parse([{"path": "unused", "filename": name} for name in by_filename])


class DrawdownBorrowerGatingTests(unittest.TestCase):
    def test_utilization_request_borrower_is_optional_while_fol_borrower_stays_required(self):
        drawdown = next(s for s in FIELDS["DRAWDOWN_INSTRUCTION"] if s["key"] == "borrower")
        fol = next(s for s in FIELDS["FACILITY_LETTER"] if s["key"] == "borrower")
        self.assertFalse(drawdown["required"])
        self.assertTrue(fol["required"])

    def test_missing_borrower_does_not_break_the_run(self):
        result = run_parse({
            "提款指令.pdf": ("DRAWDOWN_INSTRUCTION", [field("borrower", None, "missing"), field("currency", "CNY")]),
        })
        self.assertEqual(result["suggested_borrower"], "")
        self.assertEqual(result["suggested_borrower_source"], "none")
        self.assertEqual(result["suggested_currency"], "CNY")

    def test_suggestion_falls_back_to_accepted_remitter_on_the_payment_instruction(self):
        result = run_parse({
            "提款指令.pdf": ("DRAWDOWN_INSTRUCTION", [field("borrower", None, "missing")]),
            "FOL.pdf": ("FACILITY_LETTER", [field("borrower", None, "missing")]),
            "支付指令.pdf": ("PAYMENT_INSTRUCTION", [field("remitter_name", "ABCD有限公司")]),
        })
        self.assertEqual(result["suggested_borrower"], "ABCD有限公司")
        # No documentary basis: the rule table still asks where the borrower comes from, so this
        # fallback must stay labelled as an assumption and take part in no judgement.
        self.assertEqual(result["suggested_borrower_source"], "payment_remitter_assumption")

    def test_drawdown_borrower_wins_when_it_is_grounded(self):
        result = run_parse({
            "提款指令.pdf": ("DRAWDOWN_INSTRUCTION", [field("borrower", "甲公司")]),
            "支付指令.pdf": ("PAYMENT_INSTRUCTION", [field("remitter_name", "乙公司")]),
        })
        self.assertEqual(result["suggested_borrower"], "甲公司")
        self.assertEqual(result["suggested_borrower_source"], "document_field:DRAWDOWN_INSTRUCTION")

    def test_unaccepted_remitter_is_not_used_as_a_suggestion(self):
        result = run_parse({
            "支付指令.pdf": ("PAYMENT_INSTRUCTION", [field("remitter_name", None, "needs_review")]),
        })
        self.assertEqual(result["suggested_borrower"], "")


if __name__ == "__main__":
    unittest.main()
