"""The same file is not parsed twice for the same OCR provider and vision model.

Provider and vision model are part of the cache key because they decide what the text and the pixel
state actually are; a hit must also be visible in the receipt, so a reused document never reads as
freshly computed.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.parsing import jobs
from app.parsing.cache import ResultCache, file_digest, context_version
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.parsing.pipeline import ParsingPipeline, refresh_parse_result, resolve, resolve_parse_fields, validate_candidate
from app.parsing.registry import A, SCHEMA_VERSION


def fake_document(filename, pdf_file):
    return dict(doc_code="", type_code="DRAWDOWN_INSTRUCTION", type_label="提款指令",
                source_filename=filename, pdf_file=pdf_file, fields=[], status="needs_review",
                issues=[], source_sha256="0" * 64, schema_version="test")


def counting_document(issues=None):
    counter = {"calls": 0}

    def _fake(self, path, filename, pdf_url=None, type_code=None):
        counter["calls"] += 1
        document = fake_document(filename, pdf_url)
        document["issues"] = list(issues or [])
        return document

    return counter, _fake


def run_parse(cfg, uploads, fake, run_id):
    # 注入空仲裁器：这些用例只关心缓存命中/落盘，不该真的去问模型。
    # 本机起了 assistant-runtime 时，默认 runners 会真发 HTTP，一个用例要跑 45s 以上。
    pipeline = ParsingPipeline(cfg, ocr=object(), semantic=object(),
                               business_runner=lambda kind, payload: {"items": [], "model_trace": []})
    empty_context = dict(status="needs_review", issues=[], borrowers=[], allocations=[],
                         selected_borrower_id=None, selected_allocation_id=None)
    with patch.object(ParsingPipeline, "parse_document", fake), \
         patch("app.parsing.facility.analyze_facility", return_value=empty_context):
        return pipeline.parse(uploads, run_id=run_id)


class ResultCacheTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.cache_dir = Path(self.folder.name) / "cache"
        self.source = Path(self.folder.name) / "提款指令.pdf"
        self.source.write_bytes(b"document one")
        self.upload = [{"path": str(self.source), "filename": "提款指令.pdf", "pdf_url": "uploads/a/1.pdf"}]

    def settings(self, **overrides):
        # _env_file=None：缓存键必须只由用例显式给出的设置决定。否则本机 .env
        # （例如 PARSER_VISION_IMAGE_ENABLED=true）会把"改了设置"变成"没改"，
        # 用例静默变成缓存命中。
        values = dict(result_cache_dir=str(self.cache_dir), ocr_provider="textin",
                      vision_model="qwen3.8-flash")
        values.update(overrides)
        return ParserSettings(_env_file=None, **values)

    def test_same_file_and_engines_reuses_the_receipt_without_parsing_again(self):
        counter, fake = counting_document()
        first = run_parse(self.settings(), self.upload, fake, "a" * 32)
        second = run_parse(self.settings(), self.upload, fake, "b" * 32)

        self.assertEqual(counter["calls"], 1)
        self.assertNotIn("cache", first["documents"][0])
        reused = second["documents"][0]
        self.assertTrue(reused["cache"]["reused"])
        self.assertEqual(reused["cache"]["from_run_id"], "a" * 32)
        self.assertEqual(reused["source_sha256"], first["documents"][0]["source_sha256"])
        self.assertEqual(reused["doc_code"], "DRAWDOWN_INSTRUCTION-01")

    def test_refresh_only_budget_preserves_cache_but_regional_ocr_change_reparses(self):
        counter, fake = counting_document()
        run_parse(self.settings(selective_visual_call_budget=2), self.upload, fake, "a" * 32)
        reused=run_parse(self.settings(selective_visual_call_budget=0), self.upload, fake, "b" * 32)
        self.assertEqual(counter["calls"],1)
        self.assertTrue(reused["documents"][0]["cache"]["reused"])
        self.assertEqual(reused["documents"][0]["cache"]["from_run_id"],"a" * 32)
        changed=run_parse(self.settings(selective_visual_call_budget=0,regional_retry_pages=3),
                          self.upload, fake, "c" * 32)
        self.assertEqual(counter["calls"],2)
        self.assertNotIn("cache",changed["documents"][0])

    def test_reused_document_carries_this_runs_upload_identity(self):
        counter, fake = counting_document()
        run_parse(self.settings(), self.upload, fake, "a" * 32)
        moved = [dict(self.upload[0], pdf_url="uploads/b/9.pdf", filename="提款指令副本.pdf")]
        reused = run_parse(self.settings(), moved, fake, "b" * 32)["documents"][0]

        self.assertEqual(counter["calls"], 1)
        self.assertEqual(reused["pdf_file"], "uploads/b/9.pdf")
        self.assertEqual(reused["source_filename"], "提款指令副本.pdf")

    def test_another_ocr_provider_misses(self):
        counter, fake = counting_document()
        run_parse(self.settings(), self.upload, fake, "a" * 32)
        run_parse(self.settings(ocr_provider="paddle"), self.upload, fake, "b" * 32)
        self.assertEqual(counter["calls"], 2)

    def test_another_vision_model_misses(self):
        counter, fake = counting_document()
        run_parse(self.settings(), self.upload, fake, "a" * 32)
        run_parse(self.settings(vision_model="deepseek-v4.1-flash"), self.upload, fake, "b" * 32)
        self.assertEqual(counter["calls"], 2)

    def test_changed_classification_misses(self):
        counter, fake = counting_document()
        run_parse(self.settings(), self.upload, fake, "a" * 32)
        run_parse(self.settings(), [dict(self.upload[0], type_code="FACILITY_LETTER")], fake, "b" * 32)
        self.assertEqual(counter["calls"], 2)

    def test_changed_visual_settings_miss(self):
        for changed in ({"vision_image_enabled": True}, {"max_structure_calls": 0}, {"render_scale": 3}):
            with self.subTest(changed=changed):
                counter, fake = counting_document()
                run_parse(self.settings(), self.upload, fake, "a" * 32)
                run_parse(self.settings(**changed), self.upload, fake, "b" * 32)
                self.assertEqual(counter["calls"], 2)
                for entry in self.cache_dir.glob("*.json"):
                    entry.unlink()

    def test_changed_file_misses(self):
        counter, fake = counting_document()
        run_parse(self.settings(), self.upload, fake, "a" * 32)
        self.source.write_bytes(b"document one, edited")
        run_parse(self.settings(), self.upload, fake, "b" * 32)
        self.assertEqual(counter["calls"], 2)

    def test_receipt_that_recorded_a_parse_error_is_never_reused(self):
        # Re-uploading a file whose receipt carries a parse-level error must really retry it,
        # otherwise something like SEMANTIC_OUTPUT_TRUNCATED could never be cleared.
        counter, fake = counting_document([{"page": 7, "code": "SEMANTIC_OUTPUT_TRUNCATED"}])
        first = run_parse(self.settings(), self.upload, fake, "a" * 32)
        second = run_parse(self.settings(), self.upload, fake, "b" * 32)

        self.assertEqual(counter["calls"], 2)
        self.assertEqual(first["documents"][0]["issues"], [{"page": 7, "code": "SEMANTIC_OUTPUT_TRUNCATED"}])
        self.assertNotIn("cache", second["documents"][0])
        self.assertEqual(list(self.cache_dir.glob("*.json")), [])

    def test_clean_receipt_is_still_reused_after_an_errored_one(self):
        errored, bad = counting_document([{"page": 7, "code": "SEMANTIC_OUTPUT_TRUNCATED"}])
        run_parse(self.settings(), self.upload, bad, "a" * 32)
        counter, fake = counting_document()
        run_parse(self.settings(), self.upload, fake, "b" * 32)
        run_parse(self.settings(), self.upload, fake, "c" * 32)

        self.assertEqual(errored["calls"], 1)
        self.assertEqual(counter["calls"], 1)
        self.assertTrue(list(self.cache_dir.glob("*.json")))

    def test_disabled_cache_always_parses(self):
        counter, fake = counting_document()
        run_parse(self.settings(result_cache_enabled=False), self.upload, fake, "a" * 32)
        run_parse(self.settings(result_cache_enabled=False), self.upload, fake, "b" * 32)
        self.assertEqual(counter["calls"], 2)

    def test_unreadable_entry_is_a_miss_not_a_failure(self):
        counter, fake = counting_document()
        run_parse(self.settings(), self.upload, fake, "a" * 32)
        entry = next(self.cache_dir.glob("*.json"))
        entry.write_text("{ not json", encoding="utf-8")
        result = run_parse(self.settings(), self.upload, fake, "b" * 32)
        self.assertEqual(counter["calls"], 2)
        self.assertNotIn("cache", result["documents"][0])

    def test_cache_lookup_requires_the_same_digest(self):
        cache = ResultCache(True, self.cache_dir)
        digest = file_digest(self.source)
        cache.store(digest, "textin", "qwen3.8-flash", "schema", {"document": {"a": 1}}, "a" * 32)
        self.assertIsNotNone(cache.load(digest, "textin", "qwen3.8-flash", "schema"))
        self.assertIsNone(cache.load("f" * 64, "textin", "qwen3.8-flash", "schema"))

    def test_origin_run_is_named_for_entries_stored_without_one(self):
        cache = ResultCache(True, self.cache_dir)
        digest = file_digest(self.source)
        cache.store(digest, "textin", "qwen3.8-flash", "schema", {"document": {"a": 1}})
        self.assertIsNone(cache.load(digest, "textin", "qwen3.8-flash", "schema")["run_id"])
        cache.attribute([digest], "textin", "qwen3.8-flash", "schema", "c" * 32)
        self.assertEqual(cache.load(digest, "textin", "qwen3.8-flash", "schema")["run_id"], "c" * 32)

    def test_save_completed_names_the_origin_run_on_its_cache_entry(self):
        cache = ResultCache(True, self.cache_dir)
        digest = file_digest(self.source)
        version = context_version(self.settings(), SCHEMA_VERSION, "DRAWDOWN_INSTRUCTION")
        cache.store(digest, "textin", "qwen3.8-flash", version, {"document": {"a": 1}})
        result = dict(documents=[dict(source_sha256=digest, type_code="DRAWDOWN_INSTRUCTION")])
        with patch("app.parsing.jobs._sessions"), \
             patch("app.parsing.jobs._service") as service, \
             patch("app.parsing.config.get_settings", return_value=self.settings()):
            saved = jobs.save_completed(result, 7)
        service.return_value.import_completed_execution.assert_called_once()
        imported=service.return_value.import_completed_execution.call_args.kwargs
        self.assertEqual(imported["execution_id"],saved["parse_run_id"])
        self.assertEqual(imported["owner_id"],7)
        self.assertEqual(imported["result"]["documents"],result["documents"])
        record = cache.load(digest, "textin", "qwen3.8-flash", version)
        self.assertEqual(record["run_id"], saved["parse_run_id"])


class ConflictRefreshTests(unittest.TestCase):
    def receipt(self):
        page = Page(1, 100, 100, b'offline', [
            Block('first', '100.00', [.1, .1, .3, .2], .99, 'native'),
            Block('second', '200.00', [.1, .3, .3, .4], .99, 'native'),
        ])
        candidates = [validate_candidate(dict(value=value, raw_value=value,
            block_ids=[block_id], visual_state='clear'), A, [page], 'vision')
            for value, block_id in [('100.00', 'first'), ('200.00', 'second')]]
        field = resolve(A, candidates)
        return {'documents': [{'doc_code': 'PAY-01', 'type_code': 'PAYMENT_INSTRUCTION',
                               'fields': [field]}]}

    def test_cached_conflicting_candidates_are_not_automatically_verified(self):
        original = self.receipt()
        refreshed = refresh_parse_result(original)
        field = refreshed['documents'][0]['fields'][0]
        self.assertEqual(field['status'], 'conflict')
        self.assertEqual(field['verification_status'], 'conflict')
        self.assertIsNone(field['effective_value'])
        self.assertEqual(len(field['candidates']), 2)
        self.assertIsNone(original['documents'][0]['fields'][0]['value'])

    def test_incomplete_sdk_keeps_working_value_and_conflict_reminder(self):
        refreshed = resolve_parse_fields(self.receipt(), runner=lambda *_: {'items': []})
        field = next(f for f in refreshed['documents'][0]['fields'] if f['key'] == 'amount')
        self.assertEqual(field['value'], '100.00')
        self.assertEqual(field['effective_value'], '100.00')
        self.assertEqual(field['status'], 'conflict')
        self.assertEqual(field['verification_status'], 'conflict')
        self.assertEqual(field['adoption_basis'], 'prefill_unverified')
        self.assertIn('CONFLICTING_VALUES', field['issues'])


if __name__ == "__main__":
    unittest.main()
