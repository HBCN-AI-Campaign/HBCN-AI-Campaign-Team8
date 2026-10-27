import json
from pathlib import Path
import tempfile
import unittest

from app.parsing.contracts import Block, InlineObject, Page
from scripts.evaluate_ocr_only import OcrBlockCache, TextInScanOnlyProvider, score_ocr_text


BACKEND = Path(__file__).resolve().parents[1]
GOLD_BUNDLE = json.loads((BACKEND / "tests" / "fixtures" / "parser_set3_scanned_drawdown.json").read_text(encoding="utf-8"))
GOLD_DOCUMENT = GOLD_BUNDLE["documents"][0]
SET8_GOLD_BUNDLE = json.loads((BACKEND / "tests" / "fixtures" / "parser_set8.json").read_text(encoding="utf-8"))
SET8_DRAWDOWN_GOLD = next(
    document for document in SET8_GOLD_BUNDLE["documents"]
    if document["filename"] == "提款指令 - 编造完.pdf"
)


class FakeTextInSdk:
    def __init__(self):
        self.calls = []

    def analyze_document(self, path, pages):
        self.calls.append((path, [page.number for page in pages]))
        outcomes = {}
        for page in pages:
            page.inline_objects = [InlineObject(f"p{page.number}o0", "checkbox", [0.2, 0.2, 0.24, 0.24])]
            outcomes[page.number] = [Block(f"p{page.number}b0", f"page {page.number}", [0.1, 0.2, 0.4, 0.3], 0.9, "textin_sdk")]
        return outcomes

    def analyze(self, page):
        raise AssertionError("PDF scan must use one document-level SDK request")

    def close(self):
        pass


class OfflineProvider:
    mode = "paddle"

    def analyze(self, page):
        raise AssertionError("offline cache miss must not call a provider")

    def close(self):
        pass


class OfflineTextInProvider(OfflineProvider):
    mode = "textin"


class OcrOnlyEvaluationTests(unittest.TestCase):
    def test_scores_set8_frozen_gold_when_type_code_is_supplied(self):
        outcomes = {page: [] for page in range(1, SET8_DRAWDOWN_GOLD["pages"] + 1)}

        result = score_ocr_text(SET8_DRAWDOWN_GOLD, outcomes, type_code="DRAWDOWN_INSTRUCTION")

        self.assertEqual(result["gold_text_hits"]["total"], 7)
        self.assertEqual(result["option_label_text_hits"]["total"], 2)
        self.assertFalse(result["visual_selection_evaluated"])

    def test_requires_type_code_when_frozen_gold_omits_it(self):
        with self.assertRaisesRegex(ValueError, "TYPE_CODE_REQUIRED_FOR_GOLD"):
            score_ocr_text(SET8_DRAWDOWN_GOLD, {})

    def test_scores_normalized_core_text_and_option_labels_without_claiming_visual_state(self):
        outcomes = {
            1: [Block("p1b0", "Customer Name", [0.1, 0.1, 0.4, 0.2], 0.9, "test")],
            2: [
                Block("p2b0", "07 Dec 2020", [0.1, 0.1, 0.3, 0.2], 0.9, "test"),
                Block("p2b1", "19 Dec 2019", [0.1, 0.2, 0.3, 0.3], 0.9, "test"),
                Block("p2b2", "RMB", [0.1, 0.3, 0.2, 0.4], 0.9, "test"),
                Block("p2b3", "CNY 62,889,164.82", [0.1, 0.4, 0.5, 0.5], 0.9, "test"),
                Block("p2b4", "3 months", [0.1, 0.5, 0.3, 0.6], 0.9, "test"),
            ],
            3: [
                Block("p3b0", "2020-12-07", [0.1, 0.1, 0.3, 0.2], 0.9, "test"),
                Block("p3b1", "18 Jul 2025", [0.1, 0.2, 0.3, 0.3], 0.9, "test"),
                Block("p3b2", "111-012345-678", [0.1, 0.3, 0.4, 0.4], 0.9, "test"),
                Block("p3b3", "Bank entrusted payment", [0.1, 0.4, 0.5, 0.5], 0.9, "test"),
            ],
        }

        result = score_ocr_text(GOLD_DOCUMENT, outcomes)

        self.assertEqual(result["gold_text_hits"]["correct"], 7)
        self.assertEqual(result["gold_text_hits"]["total"], 7)
        self.assertEqual(result["option_label_text_hits"]["present"], 2)
        self.assertEqual(result["option_label_text_hits"]["total"], 2)
        self.assertFalse(result["visual_selection_evaluated"])

    def test_wrong_money_value_does_not_count_as_gold_text_hit(self):
        outcomes = {
            1: [],
            2: [Block("p2b0", "CNY 62,889,164.28", [0.1, 0.1, 0.5, 0.2], 0.9, "test")],
            3: [],
        }

        result = score_ocr_text(GOLD_DOCUMENT, outcomes)

        amount = next(item for item in result["gold_text_hits"]["fields"] if item["key"] == "amount")
        self.assertFalse(amount["text_hit"])

    def test_textin_scan_uses_one_document_call_and_namespaced_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pdf = root / GOLD_DOCUMENT["filename"]
            pdf.write_bytes(b"synthetic fixture bytes")
            sdk = FakeTextInSdk()
            provider = TextInScanOnlyProvider(sdk)
            cache = OcrBlockCache(provider, root / "textin" / "ocr")
            pages = [Page(number, 100, 100, f"page-{number}".encode()) for number in (1, 2, 3)]

            result = cache.analyze_pages(pdf, pages)

            self.assertEqual(sdk.calls, [(pdf, [1, 2, 3])])
            self.assertEqual((cache.live_attempts, cache.live, cache.replay), (1, 1, 0))
            self.assertTrue(all(result[number][0].method == "textin_sdk" for number in (1, 2, 3)))
            self.assertTrue(all(page.ocr_provider_attempts[0]["provider"] == "textin_sdk" for page in pages))
            self.assertTrue(all(len(page.inline_objects) == 1 for page in pages))
            self.assertEqual(len(list((root / "textin" / "ocr").glob("*.json"))), 3)

            replay_pages = [Page(number, 100, 100, f"page-{number}".encode()) for number in (1, 2, 3)]
            replay = OcrBlockCache(OfflineTextInProvider(), root / "textin" / "ocr", offline=True)
            replay_result = replay.analyze_pages(pdf, replay_pages)
            self.assertEqual(replay.replay, 3)
            self.assertTrue(all(len(replay_result[number]) == 1 for number in (1, 2, 3)))
            self.assertTrue(all(page.inline_objects[0].type == "checkbox" for page in replay_pages))

            paddle_cache = OcrBlockCache(OfflineProvider(), root / "textin" / "ocr", offline=True)
            self.assertNotEqual(cache._key(pages[0]), paddle_cache._key(pages[0]))
            paddle_replay = paddle_cache.analyze_pages(pdf, [pages[0]])
            self.assertEqual(str(paddle_replay[1]), "OFFLINE_OCR_CACHE_MISS")

    def test_offline_cache_miss_does_not_call_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            page = Page(1, 10, 10, b"synthetic-page")
            cache = OcrBlockCache(OfflineProvider(), Path(folder), offline=True)

            result = cache.analyze_pages(Path("sample.pdf"), [page])

            self.assertEqual(str(result[1]), "OFFLINE_OCR_CACHE_MISS")
            self.assertEqual((cache.live_attempts, cache.live, cache.replay), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
