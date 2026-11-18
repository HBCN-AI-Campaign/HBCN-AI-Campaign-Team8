"""Build ONE reviewed cache candidate from its same-original saved OCR receipt.

No network, OCR, model, database or in-place cache writes. The operator supplies
the actual current cache entry; this tool never changes its context/key to force a hit.
"""
from copy import deepcopy
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.parsing.config import ParserSettings
from app.parsing.contracts import Page
from app.parsing.providers import TextInSdkProvider
from app.parsing.source_geometry import block_source


def restore_record(record, response, summary, source_sha, page_count):
    document = record.get('document') or {}
    if (record.get('digest') != source_sha or document.get('source_sha256') != source_sha
            or summary.get('source_sha256') != source_sha
            or summary.get('uploaded_pdf_sha256') != source_sha or summary.get('success') is not True
            or record.get('ocr_provider') != 'textin' or document.get('page_count') != page_count
            or summary.get('original_pages') != list(range(1, page_count + 1))):
        raise ValueError('SAME_ORIGINAL_COMPLETE_RECEIPT_REQUIRED')
    expected_pages = set(range(1, page_count + 1))
    actual_pages = {element.get('page_number') for element in response.get('elements') or []
                    if isinstance(element, dict) and type(element.get('page_number')) is int}
    if actual_pages != expected_pages:
        raise ValueError('INCOMPLETE_RECEIPT_PAGES')
    pages = [Page(number, 1, 1, b'') for number in range(1, page_count + 1)]
    provider = TextInSdkProvider(ParserSettings(_env_file=None), client=object())
    normalized = provider.normalize_response(response, pages)
    if set(normalized) != expected_pages:
        raise ValueError('INCOMPLETE_RECEIPT_PAGES')
    result = deepcopy(record)
    stored = result['document'].get('ocr_text_pages') or []
    by_page = {page['page']: page for page in stored if isinstance(page, dict) and type(page.get('page')) is int}
    if len(by_page) != len(stored):
        raise ValueError('AMBIGUOUS_STORED_PAGE_IDENTITY')
    for number, blocks in normalized.items():
        page = by_page.get(number)
        if page is None:
            page = dict(page=number, text='\n'.join(block.text for block in blocks), method='stored_ocr', issues=[])
            stored.append(page)
        elif (page.get('text_origin') == 'model_transcription'
                or page.get('source_sha256', source_sha) != source_sha
                or any(block.get('source_geometry') for block in page.get('blocks') or [])):
            raise ValueError('STORED_PAGE_ALREADY_HAS_GEOMETRY_OR_CONFLICT')
        page['blocks'] = [block_source(block, number) for block in blocks]
    result['document']['ocr_text_pages'] = sorted(stored, key=lambda page: page['page'])
    before, after = deepcopy(document), deepcopy(result['document'])
    before.pop('ocr_text_pages', None); after.pop('ocr_text_pages', None)
    if before != after:
        raise AssertionError('NON_SOURCE_DOCUMENT_CHANGED')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('original', 'receipt', 'receipt-summary', 'cache-entry', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.resolve() == args.cache_entry.resolve():
        raise ValueError('OUTPUT_MUST_BE_NEW_REVIEWABLE_FILE')
    import pdfplumber
    source_sha = hashlib.sha256(args.original.read_bytes()).hexdigest()
    record = json.loads(args.cache_entry.read_text(encoding='utf-8-sig'))
    response = json.loads(args.receipt.read_text(encoding='utf-8-sig'))
    summary = json.loads(args.receipt_summary.read_text(encoding='utf-8-sig'))
    with pdfplumber.open(args.original) as original_pdf:
        page_count = len(original_pdf.pages)
    candidate = restore_record(record, response, summary, source_sha, page_count)
    # A candidate must still occupy precisely the same normal cache key.
    from app.parsing.cache import entry_path
    expected = entry_path(args.cache_entry.parent, record['digest'], record['ocr_provider'],
                          record['vision_model'], record['schema_version']).name
    if args.cache_entry.name != expected or args.output.name != expected:
        raise ValueError('CACHE_KEY_FILENAME_MISMATCH')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as handle:
        handle.write(json.dumps(candidate, ensure_ascii=False, allow_nan=False))
    audit = dict(source_sha256=source_sha, input_cache_sha256=hashlib.sha256(args.cache_entry.read_bytes()).hexdigest(),
                 receipt_sha256=hashlib.sha256(args.receipt.read_bytes()).hexdigest(),
                 output_sha256=hashlib.sha256(args.output.read_bytes()).hexdigest(),
                 output=str(args.output), cache_key_unchanged=True, document_changes=['ocr_text_pages'],
                 fields_unchanged=True, business_writes=0, ocr_calls=0, model_calls=0)
    args.output.with_suffix('.audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(audit, ensure_ascii=True))


if __name__ == '__main__':
    main()
