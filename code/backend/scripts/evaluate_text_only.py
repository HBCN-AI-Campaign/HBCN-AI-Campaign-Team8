"""Map one frozen OCR cache with an approved text model; never send page images."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.parsing.config import ParserSettings
from app.parsing.contracts import ParseError
from app.parsing.config import APPROVED_SEMANTIC_MODEL
from app.parsing.normalization import normalize
from app.parsing.pipeline import ParsingPipeline, field_equivalent
from app.parsing.preprocess import prepare
from app.parsing.providers import OpenAICompatibleVisionProvider, SYSTEM_PROMPT, TextInSdkProvider
from app.parsing.registry import FIELDS
from scripts.evaluate_ocr_only import OcrBlockCache, TextInScanOnlyProvider, _file_sha256, _read_env_file


# One shared value: docs, service and evaluation must name the same model.
APPROVED_TEXT_MODEL = APPROVED_SEMANTIC_MODEL


class TextOnlySemanticProvider:
    def __init__(self, provider):
        self.provider = provider
        self.text_calls = 0
        self.blocked_visual_calls = 0
        self.blocked_image_calls = 0
        self.seconds = 0.0
        self.usage = Counter()

    def extract(self, pages, type_code, specs, *, visual):
        if visual:
            self.blocked_visual_calls += 1
            return []
        self.text_calls += 1
        started = time.monotonic()
        try:
            return self.provider.extract(pages, type_code, specs, visual=False)
        finally:
            self.seconds += time.monotonic() - started
            usage = self.provider.last_usage or {}
            self.usage.update(usage)

    def transcribe_region(self, page, spec):
        self.blocked_image_calls += 1
        raise ParseError("TEXT_ONLY_IMAGE_CALL_BLOCKED")

    def extract_records(self, pages, spec, *, focus_page):
        self.blocked_image_calls += 1
        raise ParseError("TEXT_ONLY_IMAGE_CALL_BLOCKED")

    def close(self):
        self.provider.close()


class CachedTextOnlySemantic:
    CACHE_SCHEMA = "set8-text-only-semantic/1.0"

    def __init__(self, provider, root, *, live):
        self.provider = provider
        self.root = root
        self.live = live
        self.live_attempts = 0
        self.completed = 0
        self.failed = 0
        self.replay = 0

    @staticmethod
    def _key(pages, type_code, specs, model):
        payload = {
            "schema": CachedTextOnlySemantic.CACHE_SCHEMA,
            "prompt": SYSTEM_PROMPT,
            "model": model,
            "type_code": type_code,
            "fields": specs,
            "pages": [{
                "page": page.number,
                "image_sha256": hashlib.sha256(page.image).hexdigest(),
                "blocks": [asdict(block) for block in page.blocks],
                "checkbox_objects": [asdict(item) for item in page.inline_objects],
            } for page in pages],
        }
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    def extract(self, pages, type_code, specs, *, visual):
        if visual:
            return self.provider.extract(pages, type_code, specs, visual=True)
        key = self._key(pages, type_code, specs, self.provider.provider.cfg.vision_model)
        path = self.root / f"{key}.json"
        if path.is_file():
            self.replay += 1
            return json.loads(path.read_text(encoding="utf-8"))
        if not self.live:
            raise ParseError("OFFLINE_SEMANTIC_CACHE_MISS")
        self.live_attempts += 1
        try:
            result = self.provider.extract(pages, type_code, specs, visual=False)
        except ParseError:
            self.failed += 1
            raise
        self.root.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        self.completed += 1
        return result

    def transcribe_region(self, page, spec):
        return self.provider.transcribe_region(page, spec)

    def extract_records(self, pages, spec, *, focus_page):
        return self.provider.extract_records(pages, spec, focus_page=focus_page)

    def close(self):
        self.provider.close()


class OfflineTextInOcrCache:
    def __init__(self, cache):
        self.cache = cache

    @property
    def replay(self):
        return self.cache.replay

    def analyze_pages(self, path, pages):
        return self.cache.analyze_pages(path, pages)

    def analyze(self, page):
        raise ParseError("OFFLINE_OCR_CACHE_MISS")

    def close(self):
        self.cache.close()


def _valid_bbox(value):
    return (
        isinstance(value, list)
        and len(value) == 4
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item) for item in value)
        and 0 <= value[0] < value[2] <= 1
        and 0 <= value[1] < value[3] <= 1
    )


def score_mapping(document, gold_document, type_code):
    specs = {spec["key"]: spec for spec in FIELDS[type_code]}
    extracted = {field["key"]: field for field in document["fields"]}
    scored = []
    for expected in gold_document["fields"]:
        field = extracted.get(expected["key"], {})
        spec = specs[expected["key"]]
        target = normalize(expected["value"], spec["data_type"])
        candidates = [candidate for candidate in field.get("candidates", [])
            if candidate.get("method") == "ocr_semantic"]
        correct = []
        for candidate in candidates:
            try:
                matched = field_equivalent(normalize(candidate.get("normalized_value"), spec["data_type"]), target, spec)
            except (TypeError, ValueError, OverflowError):
                matched = False
            if matched:
                correct.append(candidate)
        located = [candidate for candidate in correct if isinstance(candidate.get("source"), dict)
            and candidate["source"].get("page") == expected["page"]
            and _valid_bbox(candidate["source"].get("bbox"))]
        scored.append({
            "key": expected["key"],
            "expected_page": expected["page"],
            "candidate_count": len(candidates),
            "correct_candidate": bool(correct),
            "correct_candidate_page_and_box_valid": bool(located),
            "field_status": field.get("status", "missing"),
            "field_issues": field.get("issues", []),
        })
    return {
        "correct_candidates": sum(item["correct_candidate"] for item in scored),
        "correct_candidates_with_page_and_valid_box": sum(item["correct_candidate_page_and_box_valid"] for item in scored),
        "gold_fields": len(scored),
        "automatic_acceptance_evaluated": False,
        "visual_selection_evaluated": False,
        "fields": scored,
    }


def _output_root(value):
    root = Path(value)
    if not root.is_absolute():
        root = BACKEND_DIR / root
    root = root.resolve()
    allowed = (BACKEND_DIR / "parser_data" / "evaluation").resolve()
    if not root.is_relative_to(allowed):
        raise ValueError("OUTPUT_MUST_BE_UNDER_PARSER_DATA_EVALUATION")
    return root


def run(source, gold_path, ai_env, ocr_cache, output_dir, *, live):
    if not live:
        raise ValueError("LIVE_TEXT_MODEL_CALL_REQUIRES_EXPLICIT_FLAG")
    source = Path(source).resolve()
    gold_path = Path(gold_path).resolve()
    ai_env = Path(ai_env).resolve()
    ocr_cache = Path(ocr_cache).resolve()
    output_dir = _output_root(output_dir)
    gold_bytes = gold_path.read_bytes()
    gold_bundle = json.loads(gold_bytes.decode("utf-8"))
    gold_document = next((item for item in gold_bundle["documents"] if item["filename"] == source.name), None)
    if gold_document is None:
        raise ValueError("SOURCE_NOT_IN_FROZEN_GOLD")
    type_code = "DRAWDOWN_INSTRUCTION"
    source_hash = _file_sha256(source)
    if source_hash != gold_document["sha256"]:
        raise ValueError("SOURCE_HASH_MISMATCH")

    page_cfg = ParserSettings(_env_file=None, render_scale=2.0)
    pages = prepare(source, page_cfg)
    if len(pages) != gold_document["pages"] or not all(page.needs_ocr for page in pages):
        raise ValueError("FROZEN_SAMPLE_PAGE_LAYOUT_MISMATCH")

    env = _read_env_file(ai_env)
    cfg = ParserSettings(
        _env_file=None,
        vision_base_url=env.get("PARSER_VISION_BASE_URL") or env.get("AI_BASE_URL", ""),
        vision_api_key=env.get("PARSER_VISION_API_KEY") or env.get("AI_API_KEY", ""),
        vision_model=APPROVED_TEXT_MODEL,
        regional_retry_pages=0,
        visual_correction_fields=0,
    )
    if not cfg.vision_base_url or not cfg.vision_api_key.get_secret_value():
        raise ValueError("APPROVED_TEXT_MODEL_CREDENTIALS_MISSING")

    ocr_cfg = ParserSettings(_env_file=None)
    ocr_cache_provider = TextInScanOnlyProvider(TextInSdkProvider(ocr_cfg))
    ocr = OcrBlockCache(ocr_cache_provider, ocr_cache, offline=True)
    cached = ocr.analyze_pages(source, pages)
    missing_pages = [number for number, outcome in cached.items()
        if isinstance(outcome, ParseError) or not outcome]
    if missing_pages:
        ocr.close()
        raise ValueError("TEXTIN_OCR_CACHE_INCOMPLETE")
    ocr.replay = 0
    offline_ocr = OfflineTextInOcrCache(ocr)

    raw_semantic = OpenAICompatibleVisionProvider(cfg)
    text_only = TextOnlySemanticProvider(raw_semantic)
    semantic = CachedTextOnlySemantic(text_only, output_dir / "semantic", live=live)
    pipeline = ParsingPipeline(cfg, ocr=offline_ocr, semantic=semantic)
    implementation_paths = sorted((BACKEND_DIR / "app" / "parsing").glob("*.py"))
    implementation_hash = hashlib.sha256(b"".join(path.name.encode() + path.read_bytes() for path in implementation_paths)).hexdigest()
    started = time.monotonic()
    try:
        document = pipeline.parse_document(source, source.name, type_code=type_code)
    finally:
        pipeline.close()
    report = {
        "schema": "text-only-field-mapping/1.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "annotation_version": gold_bundle.get("annotation_version"),
        "source_filename": source.name,
        "source_sha256": source_hash,
        "source_sha256_end": _file_sha256(source),
        "gold_sha256": hashlib.sha256(gold_bytes).hexdigest(),
        "ocr_provider": "TextIn xParse SDK cache replay; no OCR request",
        "ocr_cache_pages_replayed": offline_ocr.replay,
        "model": APPROVED_TEXT_MODEL,
        "model_input": "OCR text blocks and normalized coordinates only",
        "image_payloads_sent": 0,
        "text_model_calls": semantic.completed,
        "text_model_call_attempts": semantic.live_attempts,
        "text_model_failed_calls": semantic.failed,
        "text_model_cache_replays": semantic.replay,
        "text_model_seconds": round(text_only.seconds, 3),
        "blocked_visual_calls": text_only.blocked_visual_calls,
        "blocked_image_transcription_calls": text_only.blocked_image_calls,
        "model_usage": dict(text_only.usage),
        "seconds": round(time.monotonic() - started, 3),
        "implementation_sha256": implementation_hash,
        "document_status": document["status"],
        "document_issues": document["issues"],
        "field_status_counts": dict(Counter(field["status"] for field in document["fields"])),
        "page_diagnostics": document["page_diagnostics"],
        "gold_mapping": score_mapping(document, gold_document, type_code),
    }
    if report["source_sha256"] != report["source_sha256_end"]:
        raise ValueError("SOURCE_CHANGED_DURING_RUN")

    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    result_path = output_dir / f"text-only-result-{stamp}.json"
    report_path = output_dir / f"text-only-report-{stamp}.json"
    result_path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    report["result_file"] = result_path.name
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report, report_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--gold", default="tests/fixtures/parser_set8.json")
    parser.add_argument("--ai-env", default=".env", help="Environment file with approved endpoint/key; values are never printed")
    parser.add_argument("--ocr-cache", default="parser_data/evaluation/set8-ocr-only/textin/ocr")
    parser.add_argument("--output-dir", default="parser_data/evaluation/set8-text-only")
    parser.add_argument("--live", action="store_true", help="Permit text-only model calls; no images are sent")
    args = parser.parse_args()
    if not args.live:
        parser.error("LIVE_TEXT_MODEL_CALL_REQUIRES_EXPLICIT_FLAG")
    report, report_path = run(args.source, args.gold, args.ai_env, args.ocr_cache, args.output_dir, live=True)
    summary = {key: report[key] for key in (
        "model", "model_input", "image_payloads_sent", "ocr_cache_pages_replayed",
        "text_model_calls", "text_model_seconds", "blocked_visual_calls",
        "blocked_image_transcription_calls", "model_usage", "field_status_counts", "gold_mapping",
    )}
    summary["report"] = str(report_path)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
