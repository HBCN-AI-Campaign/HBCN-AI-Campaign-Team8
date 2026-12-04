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

    @staticmethod
    def _ocr_pages_valid(record, digest, page_count):
        from .contracts import Block, InlineObject
        if (not isinstance(digest,str) or len(digest)!=64 or
                any(c not in '0123456789abcdef' for c in digest) or
                type(page_count) is not int or page_count<1 or not isinstance(record,dict) or
                record.get('schema')!='normalized-ocr-pages/1' or record.get('source_sha256')!=digest):
            return False
        pages=record.get('pages')
        if not isinstance(pages,list) or len(pages)!=page_count:
            return False
        expected=list(range(1,page_count+1))
        if [p.get('number') for p in pages if isinstance(p,dict)]!=expected:
            return False
        if record.get('page_map')!={str(n):n for n in expected}:
            return False
        try:
            for page in pages:
                if not page.get('blocks') or page.get('errors'):
                    return False
                for block in page['blocks']:
                    item=Block(**block)
                    if not isinstance(item.text,str) or not item.text.strip() or not item.id:
                        return False
                for item in page.get('inline_objects') or []:
                    InlineObject(**item)
            json.dumps(record,allow_nan=False)
        except (TypeError,ValueError):
            return False
        return True

    def store_ocr_pages(self, record, *, provenance):
        """Import actual normalized OCR, never AI fields or invented raw responses."""
        digest=record.get('source_sha256')
        if not self._ocr_pages_valid(record,digest,len(record.get('pages') or [])):
            raise ValueError('INVALID_NORMALIZED_OCR_CACHE')
        if not isinstance(provenance,dict) or not provenance.get('kind'):
            raise ValueError('OCR_PROVENANCE_REQUIRED')
        # Source store cannot become a hidden second store of business values.
        payload={key:deepcopy(record[key]) for key in ('schema','source_sha256','page_map',
            'pages','source_version') if key in record}
        payload['provenance']=deepcopy(provenance)
        serialized=json.dumps(payload,ensure_ascii=False,sort_keys=True,allow_nan=False)
        path=self.root/'normalized_ocr'/(digest+'.json')
        with _LOCK:
            path.parent.mkdir(parents=True,exist_ok=True)
            temp=path.with_suffix('.tmp');temp.write_text(serialized,encoding='utf8');temp.replace(path)
        return hashlib.sha256(serialized.encode()).hexdigest()

    def load_ocr_pages(self, digest, page_count):
        # OCR reuse is independent of the whole-AI-result enabled switch.
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
            return None
        try:
            raw=(self.root/'normalized_ocr'/(digest+'.json')).read_bytes()
            record=json.loads(raw)
        except (OSError,ValueError):
            return None
        if not self._ocr_pages_valid(record,digest,page_count) or not record.get('provenance'):
            return None
        return {**record,'cache_sha256':hashlib.sha256(raw).hexdigest()}

    def load_source_pages(self, digest, pages, ocr_provider, *, explicit_legacy=False):
        """Reuse source evidence only; caller owns authorization and original bytes.

        Field definitions, human corrections and review results never participate
        in this lookup. Images are rendered from the current, digest-checked
        original and checked against archived image hashes where available.
        """
        record = self.load_ocr_pages(digest, len(pages))
        if record is None:
            return None
        expected = 'normalized-ocr-pages/1:' + ocr_provider + ':source-v1'
        version = record.get('source_version')
        provenance = record.get('provenance') or {}
        legacy_basis = None
        if version is not None:
            if version != expected:
                return None
        elif provenance.get('kind') == 'pipeline_ocr_or_native' and provenance.get('ocr_provider') == ocr_provider:
            # This known writer saved complete normalized pages before source-v1.
            legacy_basis = 'pipeline_provider_and_complete_pages'
        elif explicit_legacy:
            # Existing opt-in cache-only workflows are separately preflighted.
            legacy_basis = 'explicit_cache_only_request'
        else:
            return None
        for page, stored in zip(pages, record['pages']):
            image_sha = stored.get('image_sha256')
            if image_sha and image_sha != hashlib.sha256(page.image).hexdigest():
                return None
            if image_sha and (stored.get('width'), stored.get('height')) != (page.width, page.height):
                return None
        source = {key: deepcopy(record[key]) for key in ('schema', 'source_sha256', 'page_map',
            'pages', 'provenance', 'cache_sha256', 'source_version') if key in record}
        return {**source, 'compatibility': {'source_version': expected,
            'basis': legacy_basis or 'source_version_and_original_images',
            'original_images_verified': all(p.get('image_sha256') for p in record['pages'])}}

    def require_ocr_pages(self, path):
        """Preflight complete original before any worker/provider work."""
        import pypdfium2
        with pypdfium2.PdfDocument(str(path)) as pdf:
            count=len(pdf)
        record=self.load_ocr_pages(file_digest(path),count)
        if record is None:
            from .contracts import ParseError
            raise ParseError('OCR_CACHE_REQUIRED_MISSING_OR_INCOMPLETE')
        return record

    def store_ocr_receipt(self, digest, response, pages, *, input_kind):
        """Archive the actual OCR response independently of later parsing success.

        The digest identifies uploaded bytes: a PNG/crop is never a PDF digest.
        No credentials, request headers or model fields are stored here.
        """
        if not self.enabled:
            return
        if (input_kind not in {'document', 'image'} or not isinstance(digest, str)
                or len(digest) != 64 or any(char not in '0123456789abcdef' for char in digest)):
            raise ValueError('INVALID_OCR_INPUT_KIND')
        payload = json.dumps(response, ensure_ascii=False, sort_keys=True, allow_nan=False)
        response_sha = hashlib.sha256(payload.encode('utf-8')).hexdigest()
        record = dict(schema='textin-response/1', input_sha256=digest, input_kind=input_kind,
                      original_pages=list(pages), response_sha256=response_sha, response=response)
        serialized = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
        receipt_sha = hashlib.sha256(serialized.encode('utf-8')).hexdigest()
        # A page/crop image and a complete-document request have distinct roots.
        path = self.root / 'ocr_receipts' / input_kind / digest / (receipt_sha + '.json')
        with _LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix('.tmp')
            temp.write_text(serialized, encoding='utf-8')
            temp.replace(path)

    def load_ocr_receipts(self, digest, *, input_kind='document'):
        """Read exact-input receipts; callers must authorize the current original.

        Multiple genuine responses remain separate; this does not select a
        preferred response, migrate fields or automatically overwrite a cache.
        """
        if (not self.enabled or input_kind not in {'document', 'image'} or
                not isinstance(digest, str) or len(digest) != 64 or
                any(char not in '0123456789abcdef' for char in digest)):
            return []
        records = []
        for path in sorted((self.root / 'ocr_receipts' / input_kind / digest).glob('*.json')):
            try:
                record = json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(record, dict):
                    continue
                response = record.get('response')
                payload = json.dumps(response, ensure_ascii=False, sort_keys=True, allow_nan=False)
                response_sha = hashlib.sha256(payload.encode('utf-8')).hexdigest()
                receipt_sha = hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True,
                    allow_nan=False).encode('utf-8')).hexdigest()
                if (record.get('schema') != 'textin-response/1' or record.get('input_sha256') != digest
                        or record.get('input_kind') != input_kind or not isinstance(response, dict)
                        or response_sha != record.get('response_sha256') or path.stem != receipt_sha
                        or not isinstance(record.get('original_pages'), list)):
                    continue
                records.append(record)
            except (OSError, ValueError, TypeError):
                continue
        return records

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
        self._restore_receipt_geometry(document, record.get('digest'))
        document["source_filename"] = filename
        document["pdf_file"] = pdf_file
        document["cache"] = dict(reused=True, from_run_id=record.get("run_id"),
                                 ocr_provider=record.get("ocr_provider"),
                                 vision_model=record.get("vision_model"))
        return document

    def _restore_receipt_geometry(self, document, digest):
        """Enrich a returned cache copy from an exact complete-document receipt.

        Existing text, model values and located blocks are not overwritten.
        Conflicting receipts remain unselected; image/crop archives never enter
        this path. This performs no OCR, cache rewrite or business persistence.
        """
        count = document.get('page_count')
        if (document.get('source_sha256') != digest or type(count) is not int or count < 1):
            return
        pages = list(range(1, count + 1))
        candidates = {}
        from .contracts import Page, ParseError
        from .config import ParserSettings
        from .providers import TextInSdkProvider
        from .source_geometry import block_source
        provider = TextInSdkProvider(ParserSettings(_env_file=None), client=object())
        for receipt in self.load_ocr_receipts(digest):
            if receipt['original_pages'] != pages:
                continue
            try:
                blocks = provider.normalize_response(receipt['response'], [Page(n,1,1,b'') for n in pages])
                if set(blocks) != set(pages):
                    continue
                sources = {n: [block_source(block,n) for block in blocks[n]] for n in pages}
                identity = json.dumps(sources, ensure_ascii=False, sort_keys=True, allow_nan=False)
                candidates[identity] = sources
            except (ValueError, TypeError, KeyError, AttributeError, ParseError):
                continue
        if len(candidates) != 1:
            return
        sources = next(iter(candidates.values()))
        for page in document.get('ocr_text_pages') or []:
            if not isinstance(page,dict) or page.get('page') not in sources:
                continue
            actual = {block['block_id']: block for block in sources[page['page']]}
            for block in page.get('blocks') or []:
                original = actual.get(block.get('block_id'))
                if (not block.get('source_geometry') and original and original['text'] == block.get('text')
                        and original.get('source_geometry')):
                    block['source_geometry'] = deepcopy(original['source_geometry'])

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
