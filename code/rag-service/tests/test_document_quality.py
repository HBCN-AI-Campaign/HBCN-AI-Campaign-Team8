import io
import unittest
from docx import Document
from openpyxl import Workbook

from app.document_quality import assess_pages
from app.ocr import _read_text
from app.parsing import extract_pages


class DocumentQualityTests(unittest.TestCase):
    def test_mechanical_checks_preserve_multilingual_facts_without_claiming_accuracy(self):
        text = "支付指令 USD 5,000.00 / 金额不符\nPayment amount discrepancy; العربية; € 1.23"
        report = assess_pages([{"page": None, "text": text, "extraction": {"method": "native_pdf"}}])
        self.assertEqual(report["status"], "mechanically_checked")
        self.assertIn("not_ocr_accuracy", report["limits"])
        self.assertNotIn(text, str(report))
        for invalid in ["金额\ufffd错误", "USD 50\x000", "bad\ud800text"]:
            self.assertEqual(assess_pages([{"page": 1, "text": invalid}])["status"], "quarantined")
        changed = assess_pages([{"page": None, "text": text.replace("5,000", "500")}])
        self.assertNotEqual(changed["parsed_sha256"], report["parsed_sha256"])

    def test_ocr_empty_and_unmapped_units_require_review_without_fabricated_confidence(self):
        pages = [{"page": 1, "text": "完整文字", "extraction": {"method": "ocr_service"}},
                 {"page": 2, "text": ""}, {"page": 3, "text": "(cid:12)"}]
        report = assess_pages(pages)
        self.assertEqual(report["status"], "quality_review")
        self.assertEqual(report["unit_count"], 3)
        self.assertEqual(set(report["review_reasons"]), {"ocr_requires_source_comparison", "empty_unit", "unmapped_glyphs", "extraction_provenance_missing"})
        self.assertNotIn("confidence", report)

    def test_hsbc_cloud_ocr_requires_source_comparison(self):
        pages = [{"page": 3, "text": "资金应原路退回结汇银行。", "extraction": {
            "method": "hsbc_cloud_paddle_ocr", "ocr_provider": "hsbc_cloud_paddle"}}]
        report = assess_pages(pages)
        self.assertEqual(report["status"], "quality_review")
        self.assertIn("ocr_requires_source_comparison", report["review_reasons"])

    def test_bad_page_is_excluded_without_blocking_other_pages(self):
        good = {"page": 1, "text": "有效页面金额 USD 5000", "extraction": {"method": "native_pdf"}}
        invalid = {"page": 2, "text": None, "extraction": {"method": "hsbc_cloud_paddle_ocr"}}
        report = assess_pages([good, invalid])
        self.assertEqual(report["status"], "quality_review")
        self.assertEqual(report["blockers"], [])
        self.assertEqual([unit["retrieval_action"] for unit in report["units"]], ["include", "exclude"])
        self.assertIn("invalid_text_type", report["review_reasons"])

    def test_low_confidence_ocr_page_is_excluded_and_good_page_is_warned(self):
        good = {"page": 1, "text": "可读页面金额 USD 5000", "extraction": {
            "method": "hsbc_cloud_paddle_ocr", "ocr_blocks": [{"score": 0.95} for _ in range(20)]}}
        bad_scores = [0.4] * 5 + [0.7] * 10 + [0.95] * 5
        bad = {"page": 8, "text": "低质量页面", "extraction": {
            "method": "hsbc_cloud_paddle_ocr", "ocr_blocks": [{"score": score} for score in bad_scores]}}
        report = assess_pages([good, bad])
        self.assertEqual(report["status"], "quality_review")
        self.assertEqual([unit["retrieval_action"] for unit in report["units"]], ["include_with_warning", "exclude"])
        self.assertIn("low_ocr_confidence_page_excluded", report["units"][1]["review_reasons"])
        self.assertIn("low_ocr_confidence_threshold_is_not_calibrated_accuracy", report["limits"])

    def test_unicode_boms_decode_exactly_and_corrupt_bytes_remain_detectable(self):
        text = "金额 5000 USD"
        for codec in ["utf-8-sig", "utf-16", "utf-32", "gb18030"]:
            self.assertEqual(_read_text(text.encode(codec)), text)
        self.assertEqual(assess_pages([{"page": None, "text": _read_text(b'\xff')}])["status"], "quarantined")

    def test_docx_retains_table_position_and_flags_untranscribed_headers(self):
        document = Document()
        document.add_paragraph("表前条款")
        document.add_table(rows=1, cols=1).cell(0, 0).text = "金额 5000 USD"
        document.add_paragraph("表后例外")
        document.sections[0].header.paragraphs[0].text = "重要适用条件"
        content = io.BytesIO()
        document.save(content)
        pages = extract_pages("test.docx", content.getvalue())
        self.assertLess(pages[0]["text"].index("5000"), pages[0]["text"].index("表后"))
        self.assertIn("header_footer_not_transcribed", assess_pages(pages)["review_reasons"])

    def test_xlsx_missing_formula_cache_is_not_an_empty_verified_amount(self):
        book = Workbook()
        book.active.append(["金额", "USD", "=5000+5"])
        content = io.BytesIO()
        book.save(content)
        book.close()
        pages = extract_pages("test.xlsx", content.getvalue())
        self.assertIn("formula_values_missing", assess_pages(pages)["review_reasons"])
        self.assertNotIn("5005", pages[0]["text"])
