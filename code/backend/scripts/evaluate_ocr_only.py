"""Compare Paddle and TextIn OCR-only on one frozen PDF; never calls a vision model."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import sys
import time

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, InlineObject, ParseError
from app.parsing.normalization import compact, equivalent, normalize
from app.parsing.preprocess import prepare
from app.parsing.providers import PaddleHttpProvider, TextInSdkProvider
from app.parsing.registry import FIELDS
try:
    from parser_tunnel import OcrTunnel
except ModuleNotFoundError:
    from scripts.parser_tunnel import OcrTunnel


DATE_PATTERNS = (
    r"(?<!\d)\d{4}[ \t]*[-/.][ \t]*\d{1,2}[ \t]*[-/.][ \t]*\d{1,2}(?!\d)",
    r"(?<!\d)\d{4}[ \t]*年[ \t]*\d{1,2}[ \t]*月[ \t]*\d{1,2}[ \t]*日",
    r"(?<!\d)\d{1,2}[ \t]+[A-Za-z]{3,9}\.?[ \t]+\d{4}(?!\d)",
    r"(?<!\d)[A-Za-z]{3,9}\.?[ \t]+\d{1,2},?[ \t]+\d{4}(?!\d)",
)
MONEY_PATTERN = r"(?<![A-Za-z0-9])(?:CNY|RMB|USD|EUR|人民币|美元|欧元|[￥¥$])?[ \t]*[+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d)"
ACCOUNT_PATTERN = r"(?<![A-Za-z0-9])[A-Za-z0-9]+(?:[- \t][A-Za-z0-9]+)*(?![A-Za-z0-9])"
CURRENCY_ALIASES = {
    "CNY": ("CNY", "RMB", "人民币", "CNY-RENMINBI"),
    "USD": ("USD", "美元"),
    "EUR": ("EUR", "欧元"),
    "HKD": ("HKD", "港币"),
    "GBP": ("GBP", "英镑"),
    "JPY": ("JPY", "日元"),
}


def _read_env_file(path):
    values = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


class TextInScanOnlyProvider:
    """Use one xParse scan-mode PDF call without RoutedOcrProvider's Paddle fallback."""

    mode = "textin"

    def __init__(self, provider):
        self.provider = provider

    def analyze(self, page):
        return self.provider.analyze(page)

    def analyze_pages(self, path, pages):
        try:
            result = self.provider.analyze_document(path, pages)
        except ParseError as exc:
            return {
                page.number: self._record_failure(page, str(exc))
                for page in pages
            }

        outcomes = {}
        for page in pages:
            blocks = result.get(page.number, [])
            if blocks:
                page.ocr_provider_attempts.append({"provider": "textin_sdk", "status": "completed"})
                outcomes[page.number] = blocks
            else:
                outcomes[page.number] = self._record_failure(page, "OCR_NO_TEXT")
        return outcomes

    @staticmethod
    def _record_failure(page, code):
        page.ocr_provider_attempts.append({"provider": "textin_sdk", "status": "failed", "code": code})
        return ParseError(code)

    def close(self):
        self.provider.close()


class OcrBlockCache:
    """Provider-namespaced cache with offline replay and one-call TextIn PDF scans."""

    CACHE_SCHEMA = "ocr-block-cache/2-inline-checkboxes"

    def __init__(self, provider, root, offline=False):
        self.provider = provider
        self.root = root
        self.offline = offline
        self.mode = getattr(provider, "mode", "paddle")
        self.live_attempts = 0
        self.live = 0
        self.replay = 0

    def _key(self, page):
        image_hash = hashlib.sha256(page.image).hexdigest()
        return hashlib.sha256(f"{self.CACHE_SCHEMA}:{self.mode}:{image_hash}".encode()).hexdigest()

    def _read(self, page):
        page.inline_objects = []
        page.inline_object_warnings = []
        path = self.root / (self._key(page) + ".json")
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        blocks = [Block(**block) for block in payload["blocks"]]
        page.inline_objects = [InlineObject(**item) for item in payload.get("inline_objects", [])]
        page.inline_object_warnings = list(payload.get("inline_object_warnings", []))
        page.ocr_provider_attempts = list(payload.get("provider_attempts", []))
        for index, block in enumerate(blocks):
            block.id = f"p{page.number}b{index}"
        return blocks

    def _write(self, page, blocks):
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {
            "blocks": [asdict(block) for block in blocks],
            "inline_objects": [asdict(item) for item in page.inline_objects],
            "inline_object_warnings": page.inline_object_warnings,
            "provider_attempts": page.ocr_provider_attempts,
        }
        (self.root / (self._key(page) + ".json")).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
        )

    def analyze_pages(self, path, pages):
        cached = {page.number: self._read(page) for page in pages}
        if all(blocks is not None for blocks in cached.values()):
            self.replay += len(pages)
            return cached

        document_scan = self.mode == "textin" and path.suffix.lower() == ".pdf"
        if self.offline:
            self.replay += sum(blocks is not None for blocks in cached.values())
            return {
                page.number: cached[page.number] if cached[page.number] is not None
                else ParseError("OFFLINE_OCR_CACHE_MISS")
                for page in pages
            }

        outcomes = {page.number: cached[page.number] for page in pages if cached[page.number] is not None}
        missing = [page for page in pages if cached[page.number] is None]
        if document_scan:
            self.live_attempts += 1
            try:
                live = self.provider.analyze_pages(path, pages)
            except ParseError as exc:
                live = {page.number: ParseError(str(exc)) for page in pages}
            completed = any(isinstance(live.get(page.number), list) and live[page.number] for page in pages)
            self.live += int(completed)
            for page in pages:
                outcome = live.get(page.number, ParseError("OCR_NO_TEXT"))
                outcomes[page.number] = outcome
                if isinstance(outcome, list):
                    self._write(page, outcome)
        else:
            for page in missing:
                self.live_attempts += 1
                try:
                    blocks = self.provider.analyze(page)
                    if not blocks:
                        raise ParseError("OCR_NO_TEXT")
                    self.live += 1
                    outcomes[page.number] = blocks
                    self._write(page, blocks)
                except ParseError as exc:
                    outcomes[page.number] = exc
        return outcomes

    def close(self):
        self.provider.close()


def _normalized_hit(value, data_type, text):
    expected = normalize(value, data_type)
    if data_type in {"money", "decimal"}:
        candidates = re.findall(MONEY_PATTERN, text, flags=re.IGNORECASE)
    elif data_type == "account":
        candidates = re.findall(ACCOUNT_PATTERN, text)
    elif data_type == "date":
        candidates = [candidate for pattern in DATE_PATTERNS for candidate in re.findall(pattern, text)]
    elif data_type == "currency_code":
        return any(compact(alias) in compact(text) for alias in CURRENCY_ALIASES.get(expected, (str(value),)))
    else:
        return compact(expected) in compact(text)

    for candidate in candidates:
        try:
            if equivalent(normalize(candidate, data_type), expected):
                return True
        except (TypeError, ValueError, OverflowError):
            continue
    return False


def score_ocr_text(gold_document, outcomes, type_code=None):
    """Score gold text presence only; never claim field mapping or mark selection."""
    type_code = type_code or gold_document.get("type_code")
    if type_code not in FIELDS:
        raise ValueError("TYPE_CODE_REQUIRED_FOR_GOLD")
    fields = {field["key"]: field for field in FIELDS[type_code]}
    page_text = {}
    page_blocks = {}
    page_errors = {}
    for page_number, outcome in outcomes.items():
        if isinstance(outcome, ParseError):
            page_errors[str(page_number)] = str(outcome)
            page_text[page_number] = ""
            page_blocks[page_number] = []
        else:
            page_text[page_number] = "\n".join(block.text for block in outcome)
            page_blocks[page_number] = outcome

    field_hits = []
    for expected in gold_document["fields"]:
        spec = fields[expected["key"]]
        hit = _normalized_hit(expected["value"], spec["data_type"], page_text.get(expected["page"], ""))
        field_hits.append({"key": expected["key"], "page": expected["page"], "text_hit": hit})

    option_hits = []
    for case in gold_document.get("visual_cases", []):
        spec = fields[case["field"]]
        aliases = spec.get("choices", {}).get(case["expected"], [])
        text = compact(page_text.get(case["page"], ""))
        hit = any(compact(label) in text for label in [case["expected"], *aliases])
        option_hits.append({"key": case["field"], "page": case["page"], "option_label_text_hit": hit})

    successful = [blocks for blocks in page_blocks.values() if blocks]
    return {
        "pages_expected": gold_document["pages"],
        "pages_returned": len(outcomes),
        "pages_with_text": len(successful),
        "pages_failed": page_errors,
        "block_count": sum(len(blocks) for blocks in page_blocks.values()),
        "character_count": sum(len(block.text) for blocks in page_blocks.values() for block in blocks),
        "gold_text_hits": {"correct": sum(item["text_hit"] for item in field_hits), "total": len(field_hits), "fields": field_hits},
        "option_label_text_hits": {"present": sum(item["option_label_text_hit"] for item in option_hits), "total": len(option_hits), "cases": option_hits},
        "visual_selection_evaluated": False,
    }


def _backend_path(value):
    path = Path(value)
    return path if path.is_absolute() else BACKEND_DIR / path


def _evaluation_root(value):
    root = _backend_path(value).resolve()
    allowed = (BACKEND_DIR / "parser_data" / "evaluation").resolve()
    if not root.is_relative_to(allowed):
        raise ValueError("OUTPUT_MUST_BE_UNDER_PARSER_DATA_EVALUATION")
    return root


def _implementation_hash():
    digest = hashlib.sha256()
    paths = sorted((BACKEND_DIR / "app" / "parsing").glob("*.py")) + [Path(__file__).resolve()]
    for path in paths:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source_file:
        for chunk in iter(lambda: source_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Exact frozen masked PDF")
    parser.add_argument("--gold", default="tests/fixtures/parser_set3_scanned_drawdown.json")
    parser.add_argument("--type-code", choices=sorted(FIELDS), help="Required when the frozen gold document omits its type code")
    parser.add_argument("--provider", choices=("paddle", "textin"), required=True)
    parser.add_argument("--output-dir", default="parser_data/evaluation/ocr-only")
    parser.add_argument("--ssh-config-env", help="Dotenv with SSH resource path and pinned host-key SHA-256")
    parser.add_argument("--live", action="store_true", help="Permit OCR calls; default is offline cache replay only")
    parser.add_argument(
        "--authorize-textin-upload",
        action="store_true",
        help="Explicitly authorize uploading this selected document to TextIn for this run",
    )
    args = parser.parse_args()

    source = Path(args.source).resolve()
    if not source.is_file():
        parser.error("SOURCE_FILE_NOT_FOUND")
    gold_path = _backend_path(args.gold)
    gold_bytes = gold_path.read_bytes()
    gold_bundle = json.loads(gold_bytes.decode("utf-8"))
    gold = next((doc for doc in gold_bundle["documents"] if doc["filename"] == source.name), None)
    if gold is None:
        parser.error("SOURCE_NOT_IN_FROZEN_GOLD")
    type_code = args.type_code or gold.get("type_code")
    if type_code not in FIELDS:
        parser.error("TYPE_CODE_REQUIRED_FOR_GOLD")
    source_sha256_start = _file_sha256(source)
    if source_sha256_start != gold["sha256"]:
        parser.error("SOURCE_HASH_MISMATCH")
    if args.provider == "paddle" and args.live and not args.ssh_config_env:
        parser.error("LIVE_PADDLE_REQUIRES_PINNED_SSH_ROUTE")
    if args.provider == "textin" and args.ssh_config_env:
        parser.error("SSH_ROUTE_NOT_USED_FOR_TEXTIN")
    if args.provider == "textin" and args.live and not args.authorize_textin_upload:
        parser.error("TEXTIN_LIVE_REQUIRES_EXPLICIT_UPLOAD_AUTHORIZATION")
    try:
        output_root = _evaluation_root(args.output_dir)
    except ValueError as exc:
        parser.error(str(exc))

    render_cfg = ParserSettings(_env_file=None, render_scale=2.0)
    implementation_sha256_start = _implementation_hash()
    render_start = time.monotonic()
    pages = prepare(source, render_cfg)
    render_seconds = time.monotonic() - render_start
    source_sha256_after_render = _file_sha256(source)
    if source_sha256_after_render != gold["sha256"]:
        parser.error("SOURCE_CHANGED_DURING_RENDER")
    if len(pages) != gold["pages"] or not all(page.needs_ocr for page in pages):
        parser.error("FROZEN_SAMPLE_PAGE_LAYOUT_MISMATCH")

    cfg = ParserSettings(
        _env_file=BACKEND_DIR / ".env",
        ocr_base_url="http://127.0.0.1:7888",
        textin_upload_authorized=(args.provider != "textin" or args.authorize_textin_upload),
    )
    tunnel = None
    if args.ssh_config_env and args.live:
        ssh = _read_env_file(args.ssh_config_env)
        tunnel = OcrTunnel(ssh["RAG_SSH_RESOURCE_FILE"], ssh["RAG_SSH_HOST_KEY_SHA256"])
        cfg.ocr_base_url = tunnel.url

    provider = PaddleHttpProvider(cfg) if args.provider == "paddle" else TextInScanOnlyProvider(TextInSdkProvider(cfg))
    cache = OcrBlockCache(provider, output_root / args.provider / "ocr", offline=not args.live)
    ocr_start = time.monotonic()
    try:
        outcomes = cache.analyze_pages(source, pages)
        source_sha256_end = _file_sha256(source)
        implementation_sha256_end = _implementation_hash()
        scored = score_ocr_text(gold, outcomes, type_code=type_code)
        try:
            sdk_version = importlib.metadata.version("xparse-client") if args.provider == "textin" else None
        except importlib.metadata.PackageNotFoundError:
            sdk_version = None
        report = {
            "schema": "ocr-only-evaluation/1.0",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "provider": args.provider,
            "provider_mode": "xparse scan; no Paddle fallback" if args.provider == "textin" else "Paddle page OCR",
            "type_code": type_code,
            "sdk_version": sdk_version,
            "source_filename": source.name,
            "source_sha256": source_sha256_start,
            "source_sha256_after_render": source_sha256_after_render,
            "source_sha256_end": source_sha256_end,
            "source_unchanged_during_run": len({source_sha256_start, source_sha256_after_render, source_sha256_end}) == 1,
            "gold_sha256": hashlib.sha256(gold_bytes).hexdigest(),
            "annotation_status": gold_bundle.get("annotation_status"),
            "annotation_version": gold_bundle.get("annotation_version"),
            "render_scale": 2.0,
            "implementation_sha256_start": implementation_sha256_start,
            "implementation_sha256_end": implementation_sha256_end,
            "implementation_changed_during_run": implementation_sha256_start != implementation_sha256_end,
            "render_seconds": round(render_seconds, 3),
            "ocr_seconds": round(time.monotonic() - ocr_start, 3),
            "provider_calls": {"attempted": cache.live_attempts, "completed": cache.live, "cache_replayed_pages": cache.replay},
            "page_stats": [
                {
                    "page": page.number,
                    "width": page.width,
                    "height": page.height,
                    "image_sha256": hashlib.sha256(page.image).hexdigest(),
                    "status": "completed" if isinstance(outcomes.get(page.number), list) and outcomes[page.number] else "failed",
                    "blocks": len(outcomes[page.number]) if isinstance(outcomes.get(page.number), list) else 0,
                    "characters": sum(len(block.text) for block in outcomes[page.number]) if isinstance(outcomes.get(page.number), list) else 0,
                    "inline_object_counts": dict(sorted(Counter(item.type for item in page.inline_objects).items())),
                    "inline_object_warning_codes": list(page.inline_object_warnings),
                }
                for page in pages
            ],
            **scored,
            "limitations": [
                "OCR text hit is not structured-field mapping or automatic acceptance accuracy.",
                "Option-label text presence does not determine selection, deletion, or strike-through state.",
                "A single engineering-verified masked sample does not establish business-wide accuracy.",
            ],
        }
    finally:
        cache.close()
        if tunnel:
            tunnel.close()

    report_dir = output_root / args.provider
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    report_path = report_dir / f"ocr-only-{stamp}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {key: value for key, value in report.items() if key != "limitations"}
    summary["report"] = str(report_path)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not report["source_unchanged_during_run"] or report["implementation_changed_during_run"]:
        raise SystemExit(3)
    if report["pages_with_text"] != report["pages_expected"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
