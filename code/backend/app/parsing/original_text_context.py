"""Literal stored page text, separate from extracted values and model readings."""
from copy import deepcopy
import hashlib

SOURCE_METHODS = {'textin_sdk', 'paddle_http', 'stored_ocr', 'native_text', 'pdf_text'}


def original_text_context(source_sha256, pages, page_count, *, source_cache_sha256=None,
                          unresolved_conflicting_pages=()):
    """Called only with server-owned receipt/cache pages bound to this original."""
    count = page_count if type(page_count) is int and page_count > 0 else None
    accepted, rejected = {}, []
    # A prior trusted receipt's conflict is not resolved merely by an older cache.
    conflicts = {n for n in unresolved_conflicting_pages
                 if type(n) is int and n > 0 and (count is None or n <= count)}
    for page in pages or []:
        if not isinstance(page, dict):
            continue
        number = page.get('page')
        if (type(number) is not int or number < 1 or (count is not None and number > count)
                or page.get('method') not in SOURCE_METHODS
                or page.get('text_origin') == 'model_transcription'
                or not isinstance(page.get('text'), str) or not page['text'].strip()):
            if type(number) is int:
                rejected.append(number)
            continue
        # Conflicting duplicate pages are not silently replaced by the last text.
        if number in accepted and accepted[number]['text'] != page['text']:
            conflicts.add(number)
            continue
        if number in accepted:
            accepted[number]['issues'] = list(dict.fromkeys(
                (accepted[number].get('issues') or []) + (page.get('issues') or [])))
            # Equal whole-page text may arrive first without geometry and later
            # with original cell/character receipts. Preserve both sets of
            # blocks; never let input order discard the richer source anchor.
            # Conflicting copies remain distinct so locate_quote can reject
            # conflicting geometry rather than silently selecting a rectangle.
            blocks = accepted[number].get('blocks') or []
            for block in page.get('blocks') or []:
                if block not in blocks:
                    blocks.append(deepcopy(block))
            if blocks:
                accepted[number]['blocks'] = blocks
            continue
        accepted[number] = deepcopy(page)
    for number in conflicts:
        accepted.pop(number, None)
    for number, page in accepted.items():
        text_sha = hashlib.sha256(page['text'].encode('utf-8')).hexdigest()
        page['text_sha256'] = text_sha
        if not page.get('block_id'):
            # A server-owned whole-page archive identity, never a fabricated OCR block/BBox.
            page['block_id'] = f'stored-page:{source_sha256}:p{number}:{text_sha}'
            page['source_id_kind'] = 'server_stored_page_receipt'
    missing = [n for n in range(1, count + 1) if n not in accepted] if count else []
    issues = any(page.get('issues') for page in accepted.values())
    return {'source_sha256': source_sha256, 'source_kind': 'stored_original_pages',
            'source_cache_sha256': source_cache_sha256, 'page_count': count,
            'pages': [accepted[n] for n in sorted(accepted)],
            'coverage': 'complete' if count and not missing and not issues else 'partial' if accepted else 'unavailable',
            'missing_pages': missing, 'rejected_pages': sorted(set(rejected)),
            'conflicting_pages': sorted(conflicts),
            'note': '原件已存逐页文字；不是字段工作值或模型转录。缺页/识别问题不代表原件为空。'}
