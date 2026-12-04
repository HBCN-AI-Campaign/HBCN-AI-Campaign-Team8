"""Recover native PDF glyph coordinates only after exact archived-word matching."""
from copy import deepcopy
import math


def restore_native_page(path, page_number, blocks):
    """Return a source copy, or None. Never estimate glyphs from word width."""
    if not blocks or any(block.get('method') != 'pdf_text' for block in blocks):
        return None
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        if not 1 <= page_number <= len(pdf.pages):
            return None
        page = pdf.pages[page_number - 1]
        words = page.extract_words(return_chars=True) or []
        if len(words) != len(blocks):
            return None

        def polygon(value):
            box = [value['x0']/page.width, value['top']/page.height,
                   value['x1']/page.width, value['bottom']/page.height]
            if (any(not math.isfinite(n) or not 0 <= n <= 1 for n in box)
                    or box[0] >= box[2] or box[1] >= box[3]):
                return None
            return [box[0], box[1], box[2], box[1], box[2], box[3], box[0], box[3]]

        restored = []
        for block, word in zip(blocks, words):
            coordinates = polygon(word)
            box = block.get('bbox')
            if (coordinates is None or not isinstance(box, list) or len(box) != 4
                    or word['text'] != block.get('text')
                    or any(abs(a-b) > 1e-8 for a,b in zip(box, [coordinates[i] for i in (0,1,2,5)]))):
                return None
            cursor, chars = 0, []
            for char in word['chars']:
                literal = char.get('text', '')
                char_box = polygon(char)
                if (not literal or char_box is None
                        or word['text'][cursor:cursor+len(literal)] != literal):
                    return None
                chars.append(dict(index=cursor, text=literal, coordinates=char_box))
                cursor += len(literal)
            if cursor != len(word['text']):
                return None
            copied = deepcopy(block)
            copied['source_geometry'] = dict(version='native-pdf-geometry/1',
                element_id=block['id'], coordinates=coordinates, char_details=chars,
                extractor='pdfplumber', page=page_number)
            restored.append(copied)
        return dict(blocks=restored, source_kind='native_pdf',
            word_count=len(restored), glyph_count=sum(len(x['source_geometry']['char_details']) for x in restored),
            word_text_and_box_match=True, geometry_origin='original_pdf_glyphs')
