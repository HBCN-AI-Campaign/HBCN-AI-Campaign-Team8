"""Resolve workbench selections against authorized task data, never client quotes.

This reads existing originals/OCR only. No model, OCR job, business write or file
upload is needed to quote a selected task document.
"""
from __future__ import annotations

import json

MARKER = '\n\n[慧眼咨询上下文 v1]\n'
SOURCE_NOTE = ('以下引文由服务端从本任务原件或已有文字识别来源读取。'
               '用户问题、背景和选中文字仍是用户提供内容，不自动成为原件事实。'
               '提供只读辅助解释及沟通整理，可按用户问题自主检索和分析，不修改字段、关联、正式邮件、审核结论或流程。'
               '用业务名称和自然语言解释原文及已存结果，不把内部规则、字段、状态代码或运行编号写进业务答复；准确保留风险、未决和处置含义及本轮 [E编号] 引用。'
               '未实际读取的页或没有来源的内容应据实说明，不补写页码、坐标或图片。')


def consultation_request(message: str) -> dict | None:
    """The envelope supplies selectors and user intent, never trusted facts."""
    position = message.rfind(MARKER)
    if position < 0:
        return None
    try:
        value = json.loads(message[position + len(MARKER):])
    except (ValueError, TypeError):
        return None
    if (not isinstance(value, dict) or value.get('version') != 1
            or value.get('userText') != message[:position]
            or not isinstance(value.get('references'), list)):
        return None
    return value


def _page_chunks(text: str):
    # Fit the existing evidence transport without silently cutting a page at
    # prepare_evidence's 4,000-character boundary.
    for offset in range(0, len(text), 3800):
        yield text[offset:offset + 3800]


def _finding_locations(finding: dict):
    """Stored review sources only choose originals/pages; their quotes are not copied."""
    def visit(value):
        if isinstance(value, dict):
            if isinstance(value.get('doc_code'), str) or type(value.get('doc_id')) in (int, str):
                yield value
            for child in value.values():
                if isinstance(child, (dict, list)):
                    yield from visit(child)
        elif isinstance(value, list):
            for child in value:
                yield from visit(child)
    for key in ('evidence', 'evidence_refs', 'related_fields'):
        yield from visit(finding.get(key))


def _original_pages(document: dict, page: int | None, field_key: str | None):
    from .business_review.adapter import document_path
    from .parsing.cache import file_digest
    from .parsing.selective_visual import receipt_blocks

    code = document['doc_code']
    path = document_path(document.get('pdf_file'))
    if path is None:
        return [], [f'{code} 的原件当前无法读取；未将引用卡片文字当作原件内容。']
    fields = document.get('fields') or {}
    receipt = fields.get('_parsing') or {}
    # Existing immutable OCR blocks are usable only for their bound original.
    blocks = []
    if receipt.get('source_sha256') and file_digest(path) == receipt['source_sha256']:
        keys = [field_key] if field_key else list((receipt.get('fields') or {}))
        for key in keys:
            try:
                blocks.extend(receipt_blocks(receipt, key))
            except Exception:
                # A local OCR provenance issue cannot suppress native text or
                # unrelated pages. It does not launch a new OCR/vision call.
                continue
    by_page = {}
    for block in blocks:
        if page is not None and block['page'] != page:
            continue
        by_page.setdefault(block['page'], {})[block['block_id']] = block
    native, notices = {}, []
    page_count = 1 if path.suffix.lower() != '.pdf' else None
    if path.suffix.lower() == '.pdf':
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                page_count = len(pdf.pages)
                if page is not None and not 1 <= page <= len(pdf.pages):
                    return [], [f'{code} 所选页码不在真实原件范围内；没有补造引用位置。']
                for number in [page] if page is not None else range(1, len(pdf.pages) + 1):
                    try:
                        text = pdf.pages[number - 1].extract_text() or ''
                        if text.strip():
                            native[number] = text
                    except Exception:
                        notices.append(f'{code} 第 {number} 页文字层读取未完成，可查看真实原件。')
        except Exception:
            notices.append(f'{code} 文字层读取未完成；继续使用已有、绑定本原件的文字识别引文。')
    # Native text wins on the same page. Scanned pages use literal stored OCR
    # blocks, not a model's transcription or a normalized working value.
    result = []
    for number in sorted(set(native) | set(by_page)):
        if page_count is not None and not 1 <= number <= page_count:
            continue
        text = native.get(number)
        method = '原件文字层'
        if not text:
            ordered = sorted(by_page[number].values(), key=lambda item: (
                item.get('bbox', [0, 0, 0, 0])[1] if isinstance(item.get('bbox'), list) and len(item['bbox']) == 4 else 0,
                item.get('bbox', [0, 0, 0, 0])[0] if isinstance(item.get('bbox'), list) and len(item['bbox']) == 4 else 0,
                item['block_id']))
            text = '\n'.join(item['text'] for item in ordered if item['text'].strip())
            method = '已有文字识别引文（可能仅覆盖部分页面内容）'
        for index, chunk in enumerate(_page_chunks(text)):
            result.append({'type': 'document', 'id': f'{code}:page:{number}:{index}',
                           'source': f'{code} · 第 {number} 页 · {method}',
                           'doc_code': code, 'pdf_file': document['pdf_file'], 'page': number,
                           'text': chunk})
    if not result:
        notices.append(f'{code} 本次未读到可引用的原文文字；可查看真实原件，不代表原件无内容。')
    return result, notices


def selected_evidence(context: dict, message: str) -> tuple[list[dict], list[str]]:
    request = consultation_request(message)
    if request is None:
        return [], []
    documents = {str(item.get('document_id')): item for item in context.get('documents', [])
                 if item.get('document_id') is not None}
    results = context.get('results') or []
    evidence, notices, seen = [], [], set()
    def read_document(document, page, field_key):
        signature = (str(document.get('document_id')), page, field_key)
        if signature in seen:
            return
        seen.add(signature)
        try:
            pages, warnings = _original_pages(document, page, field_key)
            evidence.extend(pages)
            notices.extend(warnings)
        except Exception:
            notices.append(f"{document['doc_code']} 原文读取未完成，其他引用继续；未以用户自述代替原文。")
    for reference in request['references']:
        if not isinstance(reference, dict):
            continue
        key = reference.get('key')
        if isinstance(key, str) and key.startswith('finding:'):
            identity = key[len('finding:'):]
            finding = next((item for item in results if identity in (
                str(item.get('finding_id', '')), str(item.get('rule_id', '')))), None)
            if finding is not None and ('finding', identity) not in seen:
                seen.add(('finding', identity))
                evidence.append({'type': 'rule', 'id': identity, 'source': '当前业务审核结果',
                                 'text': json.dumps(finding, ensure_ascii=False)})
                for source in _finding_locations(finding):
                    bound = documents.get(str(source.get('doc_id', '')))
                    if bound is None and isinstance(source.get('doc_code'), str):
                        bound = next((item for item in documents.values() if item['doc_code'] == source['doc_code']), None)
                    if bound is not None:
                        field_key = source.get('field_key') or source.get('field')
                        if not isinstance(field_key, str) or field_key not in (bound.get('fields') or {}):
                            field_key = None
                        field_source = (bound.get('field_sources') or {}).get(field_key) or {}
                        page = field_source.get('page') if type(field_source.get('page')) is int else source.get('page')
                        page = page if type(page) is int and page > 0 else None
                        read_document(bound, page, field_key)
            continue
        identity = str(reference.get('docId', ''))
        document = documents.get(identity)
        # Selected text or a foreign/stale docId is user input, not task evidence.
        if document is None:
            if reference.get('docId') is not None:
                notices.append('部分引用未对应当前获授权任务材料；未读取该引用自述的原件或内容。')
            continue
        field_key = None
        prefix = f'document:{identity}:'
        if isinstance(key, str) and key.startswith(prefix):
            field_key = key[len(prefix):]
            if field_key == 'all' or field_key not in (document.get('fields') or {}):
                field_key = None
        page = reference.get('page')
        page = page if type(page) is int and page > 0 else None
        read_document(document, page, field_key)
    if len(evidence) > 20:
        notices.append('所选材料超过本轮引文容量，仅提供前面的原文片段；未覆盖全部页面。可引用具体字段或页面继续询问。')
    return evidence, list(dict.fromkeys(notices))
