"""Reuse a parsed document instead of OCR-ing the same file again.

Entries are addressed by the file's content digest **together with the OCR provider and the vision
model**: those two decide what the text and the pixel state actually are, so a hit across them would
silently mix results from different engines. A changed file, a different provider or a different
vision model all miss and are parsed again.

Entries hold real document values. They live beside the run receipts under `parser_data/`, which is
not covered by `.gitignore`: never `git add` this directory.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "parser_data" / "cache"
_LOCK = threading.RLock()


def file_digest(path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def entry_path(root_dir, digest, ocr_provider, vision_model, schema_version) -> Path:
    material = json.dumps([digest, ocr_provider, vision_model, schema_version], ensure_ascii=False)
    return Path(root_dir) / (hashlib.sha256(material.encode()).hexdigest() + ".json")


class ResultCache:
    """Content-addressed store of parsed documents, one entry per (file, engines)."""

    def __init__(self, enabled=True, root_dir=None):
        self.enabled = bool(enabled)
        self.root = Path(root_dir) if root_dir else DEFAULT_DIR

    def load(self, digest, ocr_provider, vision_model, schema_version):
        if not self.enabled or not digest:
            return None
        path = entry_path(self.root, digest, ocr_provider, vision_model, schema_version)
        try:
            with _LOCK:
                record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(record, dict) or not isinstance(record.get("document"), dict):
            return None
        if record.get("digest") != digest:
            return None
        return record

    def load_original_text(self, digest):
        """Read archived literal OCR for this original, independently of AI fields.

        The caller still authorizes the document and verifies the actual file
        digest. No directory search, provider request or cache refresh occurs.
        """
        if (not self.enabled or not isinstance(digest, str) or len(digest) != 64
                or any(char not in '0123456789abcdef' for char in digest)):
            return None
        path = self.root / 'original_text' / (digest + '.json')
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        if (not isinstance(record, dict) or record.get('schema') != 'original-text/1'
                or record.get('source_sha256') != digest
                or record.get('source_kind') != 'stored_full_ocr'
                or not isinstance(record.get('pages'), list)):
            return None
        return record

    def store(self, digest, ocr_provider, vision_model, schema_version, document, run_id=None):
        if not self.enabled or not digest:
            return
        path = entry_path(self.root, digest, ocr_provider, vision_model, schema_version)
        record = dict(digest=digest, ocr_provider=ocr_provider, vision_model=vision_model,
                      schema_version=schema_version, run_id=run_id,
                      stored_at=datetime.now(timezone.utc).isoformat(), document=deepcopy(document))
        with _LOCK:
            self.root.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(record, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            temp.replace(path)

    def reused(self, record, filename, pdf_file):
        """A document reused from a receipt: same values, but this run's own file identity."""
        document = deepcopy(record["document"])
        document["source_filename"] = filename
        document["pdf_file"] = pdf_file
        document["cache"] = dict(reused=True, from_run_id=record.get("run_id"),
                                 ocr_provider=record.get("ocr_provider"),
                                 vision_model=record.get("vision_model"))
        return document

    def attribute(self, digests, ocr_provider, vision_model, schema_version, run_id):
        """Name the origin run on entries stored before a run id existed.

        The synchronous compatibility path parses first and only later receives a receipt id, so a
        later hit would otherwise have to report "from cache, origin unknown".
        """
        if not self.enabled or not run_id:
            return
        for digest in digests:
            if not digest:
                continue
            path = entry_path(self.root, digest, ocr_provider, vision_model, schema_version)
            try:
                with _LOCK:
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if record.get("run_id"):
                        continue
                    record["run_id"] = run_id
                    temp = path.with_suffix(".tmp")
                    temp.write_text(json.dumps(record, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                    temp.replace(path)
            except (OSError, ValueError):
                continue

def context_version(cfg, schema_version, type_code):
    """Invalidate results when classification or parsing settings change; never persist secrets."""
    values = cfg.model_dump(mode="json", exclude={
        "ocr_token", "vision_api_key", "result_cache_enabled", "result_cache_dir", "runs_dir",
        # Only the existing-task image refresh uses this budget. Its own
        # source basis records it; it must not invalidate full parse/OCR reuse.
        "selective_visual_call_budget",
    })
    material = json.dumps([schema_version, type_code, values], sort_keys=True, ensure_ascii=False)
    return schema_version + ":context-v1:" + hashlib.sha256(material.encode()).hexdigest()
