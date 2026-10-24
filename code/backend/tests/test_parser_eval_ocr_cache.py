import hashlib
from pathlib import Path
import tempfile
import unittest

import httpx

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.providers import PaddleHttpProvider
from scripts.evaluate_parser import CachedOcr, require_explicit_ocr_route


def pages():
    return [Page(number, 100, 100, f"synthetic-page-{number}".encode()) for number in (1, 2)]


class TextInBatchFake:
    mode = "textin"

    def __init__(self):
        self.document_calls = []

    def analyze_pages(self, path, requested):
        self.document_calls.append((path, [page.number for page in requested]))
        outcomes = {}
        for page in requested:
            page.ocr_provider_attempts.append({"provider": "textin_sdk", "status": "completed"})
            outcomes[page.number] = [Block(f"p{page.number}b0", "synthetic", [.1, .2, .5, .3], .9, "textin_sdk")]
        return outcomes

    def analyze(self, page):
        raise AssertionError("TextIn PDF scan must use the document batch API")

    def close(self):
        pass


class NoCallProvider:
    mode = "textin"

    def analyze_pages(self, path, requested):
        raise AssertionError("offline replay must not call a provider")

    def analyze(self, page):
        raise AssertionError("offline replay must not call a provider")

    def close(self):
        pass


class ParserEvalOcrCacheTests(unittest.TestCase):
    def test_live_evaluation_requires_explicit_ocr_route(self):
        with self.assertRaisesRegex(ValueError, "LIVE_OCR_ROUTE_REQUIRED"):
            require_explicit_ocr_route(offline=False, ssh_config_env=None, ocr_url=None)
        require_explicit_ocr_route(offline=True, ssh_config_env=None, ocr_url=None)
        require_explicit_ocr_route(offline=False, ssh_config_env="../rag-service/.env", ocr_url=None)
        require_explicit_ocr_route(offline=False, ssh_config_env=None, ocr_url="http://127.0.0.1:17888")

    def test_textin_pdf_uses_one_document_call_and_replays_page_cache_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "ocr"
            pdf = Path(folder) / "synthetic.pdf"
            pdf.write_bytes(b"synthetic PDF bytes")
            provider = TextInBatchFake()
            live = CachedOcr(provider, root)

            result = live.analyze_pages(pdf, pages())

            self.assertEqual(provider.document_calls, [(pdf, [1, 2])])
            self.assertEqual((live.live_attempts, live.live, live.replay), (1, 1, 0))
            self.assertEqual([result[n][0].text for n in (1, 2)], ["synthetic", "synthetic"])
            self.assertEqual(len(list(root.glob("*.json"))), 2)

            replay = CachedOcr(NoCallProvider(), root, offline=True)
            cached = replay.analyze_pages(pdf, pages())

            self.assertEqual(replay.replay, 2)
            self.assertEqual((replay.live_attempts, replay.live), (0, 0))
            self.assertEqual([cached[n][0].text for n in (1, 2)], ["synthetic", "synthetic"])

    def test_textin_cache_namespace_does_not_collide_with_legacy_paddle_key(self):
        page = pages()[0]
        textin = CachedOcr(TextInBatchFake(), Path("unused"))
        with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
            provider = PaddleHttpProvider(ParserSettings(_env_file=None), client=client)
            paddle = CachedOcr(provider, Path("unused"))

            self.assertEqual(paddle._key(page), hashlib.sha256(page.image).hexdigest())
            self.assertNotEqual(textin._key(page), paddle._key(page))

    def test_offline_partial_cache_reports_miss_without_provider_call(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "ocr"
            pdf = Path(folder) / "synthetic.pdf"
            pdf.write_bytes(b"synthetic PDF bytes")
            live = CachedOcr(TextInBatchFake(), root)
            live.analyze_pages(pdf, pages())
            second_page = pages()[1]
            (root / f"{CachedOcr(TextInBatchFake(), root)._key(second_page)}.json").unlink()

            offline = CachedOcr(NoCallProvider(), root, offline=True)
            outcomes = offline.analyze_pages(pdf, pages())

            self.assertEqual(offline.replay, 1)
            self.assertEqual(outcomes[1][0].text, "synthetic")
            self.assertIsInstance(outcomes[2], ParseError)
            self.assertEqual(str(outcomes[2]), "OFFLINE_OCR_CACHE_MISS")
            self.assertEqual(offline.live_attempts, 0)


if __name__ == "__main__":
    unittest.main()
