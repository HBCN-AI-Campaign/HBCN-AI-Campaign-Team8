"""Small authored PDF ground truth using existing pypdf/Pillow, no model labels."""
import io

from PIL import Image, ImageDraw
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject


def array(values):
    return ArrayObject([FloatObject(v) for v in values])


def stream(writer, content, properties=None):
    value = DecodedStreamObject()
    value.set_data(content)
    value.update({NameObject(k): v for k, v in (properties or {}).items()})
    return writer._add_object(value)


def image(writer, text=None, pattern=False):
    picture = Image.new('RGB', (500, 120), 'white' if text else '#d8edf5')
    draw = ImageDraw.Draw(picture)
    if text:
        draw.text((25, 40), text, fill='black', font_size=26)
    elif pattern:
        for x in range(0, 500, 25):
            for y in range(0, 120, 25):
                if (x + y) % 50 == 0:
                    draw.rectangle((x, y, x+20, y+20), fill='black')
    try:
        return stream(writer, picture.tobytes(), {
            '/Type': NameObject('/XObject'), '/Subtype': NameObject('/Image'),
            '/Width': NumberObject(500), '/Height': NumberObject(120),
            '/ColorSpace': NameObject('/DeviceRGB'), '/BitsPerComponent': NumberObject(8)})
    finally:
        picture.close()


def page(writer, text, commands=b'', objects=None, *, invisible=False):
    value = writer.add_blank_page(width=600, height=800)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    value[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)}),
        NameObject('/XObject'): DictionaryObject({NameObject(k): v for k, v in (objects or {}).items()})})
    text_bytes = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)').encode('ascii')
    native = b'BT /F1 10 Tf 50 690 Td ' + (b'3 Tr ' if invisible else b'') + b'(' + text_bytes + b') Tj ET\n'
    value[NameObject('/Contents')] = stream(writer, commands + b'\n' + native)
    return value


def fixtures():
    results = {}
    writer = PdfWriter()
    banner, code = image(writer), image(writer, pattern=True)
    page(writer, 'SYNTHETIC mixed: USD 5000 must not change.',
         b'q 200 0 0 30 50 720 cm /Banner Do Q q 60 0 0 60 480 40 cm /Code Do Q',
         {'/Banner': banner, '/Code': code})
    page(writer, 'SYNTHETIC page two has no image; USD 5000.')
    inline = b'q 40 0 0 20 90 500 cm BI /W 2 /H 2 /CS /RGB /BPC 8 ID ' + b'\x11\x88\xcc' * 4 + b' EI Q'
    page(writer, 'SYNTHETIC inline image page; USD 5000.', inline)
    output = io.BytesIO(); writer.write(output); results['mixed'] = output.getvalue()

    writer = PdfWriter()
    body = image(writer, 'USD 5000 MUST NOT CHANGE')
    page(writer, 'SYNTHETIC body-image amount is not in native text.',
         b'q 500 0 0 120 50 450 cm /Body Do Q', {'/Body': body})
    output = io.BytesIO(); writer.write(output); results['body_image'] = output.getvalue()

    writer = PdfWriter()
    scanned = image(writer, 'VISIBLE USD 5000 NOT 500')
    page(writer, 'SYNTHETIC hidden OCR says USD 500.', b'q 600 0 0 800 0 0 cm /Scan Do Q',
         {'/Scan': scanned}, invisible=True)
    output = io.BytesIO(); writer.write(output); results['hidden_layer'] = output.getvalue()

    writer = PdfWriter()
    img = image(writer)
    inner = stream(writer, b'q 20 0 0 10 5 10 cm /Img Do Q', {
        '/Type': NameObject('/XObject'), '/Subtype': NameObject('/Form'), '/BBox': array([0, 0, 100, 100]),
        '/Resources': DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/Img'): img})})})
    outer = stream(writer, b'q 1 0 0 1 40 30 cm /Inner Do Q', {
        '/Type': NameObject('/XObject'), '/Subtype': NameObject('/Form'), '/BBox': array([0, 0, 150, 150]),
        '/Resources': DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/Inner'): inner})})})
    value = page(writer, 'SYNTHETIC rotated cropped repeated nested images; USD 5000.',
        b'q 50 0 0 40 100 600 cm /Direct Do Q q 1 0 0 1 150 200 cm /Outer Do Q q 1 0 0 1 350 400 cm /Outer Do Q',
        {'/Direct': img, '/Outer': outer})
    value.cropbox.lower_left = (20, 30); value.cropbox.upper_right = (560, 760); value.rotate(90)
    output = io.BytesIO(); writer.write(output); results['transforms'] = output.getvalue()
    return results
