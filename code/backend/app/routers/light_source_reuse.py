"""Local, possession-checked source reuse for the independent native workflow.

No task working values or review decisions are accepted. Historical parser
field extractions are retained only inside source_artifact, never adopted as
native business fields. The caller authorizes its task before this request.
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
from copy import deepcopy

from fastapi import APIRouter, HTTPException, Request

from ..parsing.cache import ResultCache, context_version, entry_path
from ..parsing.config import ParserSettings
from ..parsing.preprocess import PDFIUM_LOCK, render_selected_pages
from ..parsing.native_source import restore_native_page

router = APIRouter(prefix="/api/internal/light-source", tags=["local-source-reuse"])


def parser_source_artifacts(cache: ResultCache, digest: str, provider: str, cfg):
    """Archive existing full parser outputs under their own immutable identity.

    This follows load_source's SHA/provider/context-address checks, but keeps
    older contexts explicitly historical. Native consumers never adopt these
    fields; they are source extractions, not another task's working values.
    """
    artifacts = []
    for path in sorted(cache.root.glob('*.json')):
        try:
            raw = path.read_bytes()
            record = json.loads(raw)
            document = record.get('document')
            version = record.get('schema_version', '')
            source_schema, marker, _ = version.partition(':context-v1:')
            if (not isinstance(document, dict) or not marker
                    or record.get('digest') != digest or document.get('source_sha256') != digest
                    or record.get('ocr_provider') != provider or not record.get('vision_model')
                    or path != entry_path(cache.root, digest, provider, record['vision_model'], version)):
                continue
            pages = document.get('ocr_text_pages') or []
            count = document.get('page_count')
            if type(count) is not int or [page.get('page') for page in pages] != list(range(1, count + 1)):
                continue
            # Preserve the whole source artifact, including its OCR/visual
            # candidates, structure attempts and source references. Do not map
            # or overwrite its old field keys with native business field keys.
            artifacts.append(dict(source_sha256=digest, cache_sha256=hashlib.sha256(raw).hexdigest(),
                schema_version=version, ocr_provider=provider, vision_model=record['vision_model'],
                context_compatible=context_version(cfg, source_schema, document.get('type_code')) == version,
                reuse_scope='source_evidence_only', source_artifact=document))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return artifacts


def source_reply(original: bytes, page_number: int, roots: list[Path]):
    import pypdfium2 as pdfium
    digest = hashlib.sha256(original).hexdigest()
    with tempfile.TemporaryDirectory(prefix="light-source-") as temporary:
        path = Path(temporary) / 'original.pdf'
        path.write_bytes(original)
        try:
            with PDFIUM_LOCK, pdfium.PdfDocument(str(path)) as pdf:
                count = len(pdf)
            if not 1 <= page_number <= count:
                raise HTTPException(422, "source_page_out_of_range")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(422, "source_pdf_invalid") from None
        for root in roots:
            cache = ResultCache(root_dir=root)
            record = cache.load_ocr_pages(digest, count)
            if record is None:
                continue
            provider = (record.get('provenance') or {}).get('ocr_provider')
            version = record.get('source_version')
            if provider not in {'textin', 'paddle'}:
                continue
            if version and version != f'normalized-ocr-pages/1:{provider}:source-v1':
                continue
            if not version and (record.get('provenance') or {}).get('kind') != 'pipeline_ocr_or_native':
                continue
            page = record['pages'][page_number - 1]
            if not all(isinstance(block.get('bbox'), list) and len(block['bbox']) == 4 for block in page['blocks']):
                continue
            cfg = ParserSettings(_env_file=None)
            rendered, issues = render_selected_pages(path, [page_number], cfg)
            if issues or len(rendered) != 1:
                continue
            image = rendered[0]
            if (page.get('width'), page.get('height')) != (image.width, image.height):
                continue
            image_hash = hashlib.sha256(image.image).hexdigest()
            if page.get('image_sha256') and page['image_sha256'] != image_hash:
                continue
            receipts = cache.load_ocr_receipts(digest)
            artifacts = parser_source_artifacts(cache, digest, provider, cfg)
            native = restore_native_page(path, page_number, page['blocks'])
            if native:
                page = {**deepcopy(page), 'blocks': native['blocks']}
            fine_geometry = all(block.get('source_geometry') for block in page['blocks'])
            missing = (([] if fine_geometry else ['source_geometry_missing'])
                + ([] if receipts or native else ['raw_receipts_missing'])
                + ([] if page.get('image_sha256') or native else ['cached_image_fingerprint_missing']))
            layers = dict(original_page=True, normalized_ocr=True, raw_receipts=bool(receipts),
                fine_geometry=fine_geometry, parser_source_artifact=bool(artifacts),
                visual_observations=any(item['source_artifact'].get('visual_observations') for item in artifacts),
                visual_field_candidates=any(any(candidate.get('method') == 'vision' for field in item['source_artifact'].get('fields', [])
                    for candidate in field.get('candidates', [])) for item in artifacts),
                structure_attempts=any(item['source_artifact'].get('structure_attempts') for item in artifacts))
            return dict(hit=True, schema='light-source-page/1', source_sha256=digest,
                source_version='native-pdf-source/1' if native else version or f'normalized-ocr-pages/1:{provider}:source-v1',
                source_version_basis='same_sha_original_word_and_glyph_match' if native else 'explicit_version' if version else 'known_pipeline_writer',
                cache_sha256=record['cache_sha256'], provider='native_pdf' if native else provider, page_count=count,
                page=page, image_sha256=image_hash, image_base64=base64.b64encode(image.image).decode('ascii'),
                original_images_verified=bool(page.get('image_sha256')),
                original_page_render_verified=True,
                source_integrity_verified=bool(native),
                source_kind='native_pdf' if native else 'ocr',
                raw_receipts_status='not_applicable' if native else 'available' if receipts else 'missing',
                native_geometry={key: value for key,value in native.items() if key!='blocks'} if native else None,
                geometry_level='source_geometry' if fine_geometry else 'block_only',
                complete_ocr_source=not missing,
                source_layers=layers, parser_source_artifacts=artifacts,
                complete_source=bool(native and artifacts),
                completeness_scope='original_native_text_and_existing_parser_artifacts' if native else 'ocr_source_only',
                completeness_gaps=missing if native and artifacts else [*missing, 'full_parse_layer_compatibility_not_verified'],
                ungenerated_layers=[key for key in ('visual_observations','structure_attempts') if not layers[key]],
                raw_receipts=receipts, raw_receipts_available=bool(receipts),
                provenance={**record['provenance'],
                    **({'actual_source':'pdf_native_text','ocr_executed':False} if native else {})})
    return dict(hit=False, source_sha256=digest, reason='compatible_complete_source_not_found')


@router.post('/reuse')
async def reuse(request: Request, page: int = 1):
    secret = os.environ.get('LIGHT_SOURCE_REUSE_TOKEN', '')
    authorization = request.headers.get('authorization', '')
    if (not secret or request.client is None or request.client.host not in {'127.0.0.1', '::1'}
            or not hmac.compare_digest(authorization, 'Bearer ' + secret)):
        raise HTTPException(403, 'local_source_access_denied')
    maximum = ParserSettings(_env_file=None).max_file_bytes
    content_length = request.headers.get('content-length')
    if content_length and int(content_length) > maximum:
        raise HTTPException(413, 'source_file_too_large')
    original = await request.body()
    if not original or len(original) > maximum:
        raise HTTPException(413, 'source_file_size_invalid')
    roots = [Path(value) for value in os.environ.get('LIGHT_SOURCE_CACHE_DIRS', '').split(os.pathsep) if value]
    if not roots:
        raise HTTPException(503, 'source_cache_unconfigured')
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(source_reply, original, page, roots)
