import unittest
from pathlib import Path
import tempfile
from types import SimpleNamespace

from app.parsing.contracts import Block, Page, ParseError
from scripts.evaluate_text_only import CachedTextOnlySemantic, TextOnlySemanticProvider, score_mapping


class TextOnlyProviderTests(unittest.TestCase):
    def test_visual_and_image_calls_are_blocked_without_touching_delegate(self):
        class Delegate:
            def __init__(self):
                self.calls = []

            def extract(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                return []

            def close(self):
                pass

        delegate = Delegate()
        provider = TextOnlySemanticProvider(delegate)
        self.assertEqual(provider.extract([], "DRAWDOWN_INSTRUCTION", [], visual=True), [])
        with self.assertRaisesRegex(ParseError, "TEXT_ONLY_IMAGE_CALL_BLOCKED"):
            provider.transcribe_region(None, {})
        with self.assertRaisesRegex(ParseError, "TEXT_ONLY_IMAGE_CALL_BLOCKED"):
            provider.extract_records([], {}, focus_page=1)
        self.assertEqual(delegate.calls, [])
        self.assertEqual(provider.blocked_visual_calls, 1)
        self.assertEqual(provider.blocked_image_calls, 2)

    def test_text_response_cache_prevents_duplicate_model_calls_and_never_stores_page_image(self):
        class Delegate:
            cfg = SimpleNamespace(vision_model="deepseek-v4.1-flash")
            last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

            def __init__(self):
                self.calls = 0

            def extract(self, pages, type_code, specs, *, visual):
                self.calls += 1
                return [{"key": "date", "value": "2020-12-07"}]

            def close(self):
                pass

        delegate = Delegate()
        with tempfile.TemporaryDirectory() as folder:
            semantic = CachedTextOnlySemantic(TextOnlySemanticProvider(delegate), Path(folder), live=True)
            page = Page(1, 100, 100, b"private-page-pixels", [Block("p1b0", "2020-12-07", [0.1, 0.2, 0.4, 0.3], 0.9, "textin_sdk")])

            first = semantic.extract([page], "DRAWDOWN_INSTRUCTION", [], visual=False)
            second = semantic.extract([page], "DRAWDOWN_INSTRUCTION", [], visual=False)

            self.assertEqual(first, second)
            self.assertEqual(delegate.calls, 1)
            self.assertEqual((semantic.completed, semantic.replay), (1, 1))
            cache_file = next(semantic.root.glob("*.json"))
            self.assertNotIn(b"private-page-pixels", cache_file.read_bytes())

    def test_offline_text_cache_miss_does_not_call_model(self):
        class Delegate:
            cfg = SimpleNamespace(vision_model="deepseek-v4.1-flash")
            last_usage = None

            def extract(self, *args, **kwargs):
                raise AssertionError("offline cache miss must not call the model")

            def close(self):
                pass

        semantic = CachedTextOnlySemantic(TextOnlySemanticProvider(Delegate()), Path("missing-cache"), live=False)
        with self.assertRaisesRegex(ParseError, "OFFLINE_SEMANTIC_CACHE_MISS"):
            semantic.extract([], "DRAWDOWN_INSTRUCTION", [], visual=False)

    def test_text_mapping_reports_gold_accuracy_and_page_box_separately(self):
        gold = {"fields": [{"key": "date", "page": 1, "value": "2020-12-07"}]}
        candidate = {
            "method": "ocr_semantic",
            "normalized_value": "2020-12-07",
            "source": {"page": 1, "bbox": [0.1, 0.2, 0.4, 0.3]},
            "issues": ["PIXEL_VERIFICATION_REQUIRED"],
        }
        document = {"fields": [{"key": "date", "status": "needs_review", "issues": ["PIXEL_VERIFICATION_REQUIRED"], "candidates": [candidate]}]}

        result = score_mapping(document, gold, "DRAWDOWN_INSTRUCTION")

        self.assertEqual(result["correct_candidates"], 1)
        self.assertEqual(result["correct_candidates_with_page_and_valid_box"], 1)
        self.assertFalse(result["automatic_acceptance_evaluated"])
        self.assertFalse(result["visual_selection_evaluated"])

    def test_text_mapping_does_not_accept_wrong_page_or_invalid_box_as_located(self):
        gold = {"fields": [{"key": "date", "page": 1, "value": "2020-12-07"}]}
        candidate = {
            "method": "ocr_semantic",
            "normalized_value": "2020-12-07",
            "source": {"page": 2, "bbox": [0.1, 0.2, 1.1, 0.3]},
            "issues": [],
        }
        document = {"fields": [{"key": "date", "status": "needs_review", "issues": [], "candidates": [candidate]}]}

        result = score_mapping(document, gold, "DRAWDOWN_INSTRUCTION")

        self.assertEqual(result["correct_candidates"], 1)
        self.assertEqual(result["correct_candidates_with_page_and_valid_box"], 0)


if __name__ == "__main__":
    unittest.main()
