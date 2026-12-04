"""Literal OCR/native-PDF geometry, never estimated from text width."""
from copy import deepcopy
import math
import unicodedata


def quad_bbox(coordinates):
    if (not isinstance(coordinates, list) or len(coordinates) != 8 or
            not all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1
                    for v in coordinates)):
        return None
    xs, ys = coordinates[::2], coordinates[1::2]
    box = [min(xs), min(ys), max(xs), max(ys)]
    return box if box[0] < box[2] and box[1] < box[3] else None


def textin_geometry(element, get):
    """Keep provider IDs, literal cell text and real polygons, not recognition guesses."""
    def read(value, id_key):
        result = {key: deepcopy(get(value, key)) for key in
                  (id_key, 'text', 'coordinates', 'row', 'col', 'row_span', 'col_span')
                  if get(value, key) is not None}
        chars = get(value, 'char_details')
        if isinstance(chars, list):
            result['char_details'] = [
                {key: deepcopy(get(char, key)) for key in ('index', 'text', 'coordinates')
                 if get(char, key) is not None} for char in chars]
        return result
    result = read(element, 'element_id')
    result.pop('text', None)  # The enclosing Block already owns this exact text.
    if quad_bbox(result.get('coordinates')) is None:
        coordinates = get(get(element, 'metadata'), 'coordinates')
        if quad_bbox(coordinates) is not None:
            result['coordinates'] = deepcopy(coordinates)
    cells = get(get(element, 'table_structure'), 'cells')
    if isinstance(cells, list):
        result['cells'] = [read(cell, 'cell_id') for cell in cells]
    return {'version': 'textin-geometry/1', **result}


def block_source(block, page, *, geometry=True):
    source = dict(block_id=block.id, page=page, bbox=deepcopy(block.bbox),
                  text=block.text, method=block.method, score=block.score)
    if geometry and block.source_geometry:
        source['source_geometry'] = deepcopy(block.source_geometry)
    return source


def transform_geometry(geometry, transform):
    """Apply the existing crop affine transform to every actual polygon."""
    value = deepcopy(geometry)
    def walk(node):
        if isinstance(node, dict):
            coordinates = node.get('coordinates')
            if quad_bbox(coordinates) is not None:
                node['coordinates'] = [v for x, y in zip(coordinates[::2], coordinates[1::2])
                                       for v in transform(x, y)]
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)
    walk(value)
    return value


def _text_offsets(text):
    """Comparison view with raw string offsets; no invented character positions."""
    chars, offsets = [], []
    for index, char in enumerate(text):
        for visible in unicodedata.normalize('NFKC', char).casefold():
            if not visible.isspace():
                chars.append(visible); offsets.append(index)
    return ''.join(chars).rstrip(), offsets


def _ranges(text, quote):
    normalized, offsets = _text_offsets(text)
    target, _ = _text_offsets(quote.strip())
    if not target:
        return []
    result, cursor = [], 0
    while (start := normalized.find(target, cursor)) >= 0:
        result.append([offsets[start], offsets[start + len(target) - 1] + 1])
        cursor = start + 1
    return result


def _range_box(source, start, end):
    text = source['text']
    chars = {}
    for char in source.get('char_details') or []:
        index, literal = char.get('index'), char.get('text')
        if (type(index) is int and isinstance(literal, str) and literal and
                0 <= index < len(text) and text[index:index + len(literal)] == literal):
            chars.setdefault(index, []).append(char)
    boxes, cursor = [], start
    while cursor < end:
        candidates = chars.get(cursor) or []
        if len(candidates) != 1:
            break
        char = candidates[0]
        box = quad_bbox(char.get('coordinates'))
        if box is None or cursor + len(char['text']) > end:
            break
        boxes.append(box); cursor += len(char['text'])
    if boxes and cursor == end:
        return [min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes)], 'character'
    return quad_bbox(source.get('coordinates')), 'cell' if source.get('cell_id') else 'block'


def locate_quote(sources, quote, page, selector=None):
    """Return one source occurrence, or None. Repeated text needs explicit source IDs."""
    if not isinstance(quote, str) or type(page) is not int:
        return None
    selector = selector or {}
    matches = {}
    for source in sources:
        if (source.get('page') != page or source.get('text_origin') == 'model_transcription'
                or source.get('method') not in {'textin_sdk', 'textin_sdk_region', 'pdf_text'}):
            continue
        geometry = source.get('source_geometry') or {}
        expected = 'native-pdf-geometry/1' if source.get('method') == 'pdf_text' else 'textin-geometry/1'
        if geometry.get('version') != expected:
            continue
        identity = {key: source.get(key) for key in ('block_id',)}
        identity['element_id'] = geometry.get('element_id')
        if any(selector.get(key) is not None and selector[key] != identity.get(key)
               for key in ('block_id', 'element_id')):
            continue
        cells = geometry.get('cells') or []
        parts = cells if cells else [{**geometry, 'text': source.get('text')}]
        for part in parts:
            if not isinstance(part.get('text'), str):
                continue
            if selector.get('cell_id') is not None and selector['cell_id'] != part.get('cell_id'):
                continue
            for start, end in _ranges(part['text'], quote):
                if selector.get('text_range') is not None and selector['text_range'] != [start, end]:
                    continue
                box, precision = _range_box(part, start, end)
                location = ({**identity, 'page': page, 'bbox': box, 'text_range': [start, end],
                             'precision': precision} if box is not None else None)
                if location and part.get('cell_id') is not None:
                    location['cell_id'] = part['cell_id']
                key = (source.get('block_id'), identity['element_id'], part.get('cell_id'), start, end)
                # Conflicting duplicates must not silently select the last copy.
                if key in matches and matches[key] != location:
                    return None
                matches[key] = location
    return next(iter(matches.values())) if len(matches) == 1 else None


def page_sources(pages, identity=None):
    """Only persisted original-page blocks; values and model quotes are never searched."""
    def same_original(value):
        return (value.get('text_origin') != 'model_transcription' and
                (identity is None or all(value.get(key, identity.get(key)) == identity.get(key)
                 for key in ('source_sha256', 'doc_id', 'doc_code', 'pdf_file'))))
    return [source for page in pages or [] if isinstance(page, dict) and same_original(page)
            for source in page.get('blocks') or [] if isinstance(source, dict)
            and source.get('page') == page.get('page') and same_original(source)]


def cell_source_catalog(document):
    """Expose actual cell identities for model selection, without dense polygons."""
    rows=[]
    for source in page_sources(document.get('ocr_text_pages'),document):
        geometry=source.get('source_geometry') or {}
        if geometry.get('version')!='textin-geometry/1':
            continue
        for cell in geometry.get('cells') or []:
            if cell.get('cell_id') and isinstance(cell.get('text'),str):
                rows.append(dict(doc_code=document.get('doc_code'),
                    source_sha256=document.get('source_sha256'),page=source['page'],
                    block_id=source.get('block_id'),element_id=geometry.get('element_id'),
                    **{key:deepcopy(cell[key]) for key in
                       ('cell_id','text','row','col','row_span','col_span') if key in cell}))
    return rows


def without_character_geometry(value):
    """Keep page text and field source IDs; dense OCR geometry stays server-side."""
    if isinstance(value, dict):
        return {key: without_character_geometry(child) for key, child in value.items()
                if key not in {'char_details', 'source_geometry'}
                and not (key == 'blocks' and value.get('method') in {'stored_ocr', 'native_text'}
                         and isinstance(value.get('text'), str))}
    if isinstance(value, list):
        return [without_character_geometry(child) for child in value]
    return value
