import io
import unittest
from unittest.mock import patch

from PIL import Image

from app.document_quality import assess_pages
from app.parsing import extract_pages
from app.pdf_layout import locate_images, render_page
from pdf_fixtures import fixtures


class PdfImageLocationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pdfs = fixtures()

    def test_mixed_pages_and_inline_images_preserve_native_text_and_risk_per_page(self):
        pages = extract_pages('mixed.pdf', self.pdfs['mixed'])
        self.assertEqual([len(p['extraction']['visual_review']['images']) for p in pages], [2, 0, 1])
        self.assertEqual([p['extraction']['review_reasons'] for p in pages],
                         [['pdf_images_or_ocr_layer_unverified'], [], ['pdf_images_or_ocr_layer_unverified']])
        self.assertEqual(pages[0]['extraction']['visual_review']['images'][0]['display_bbox'], [50, 50, 250, 80])
        self.assertEqual(pages[0]['extraction']['visual_review']['images'][1]['display_bbox'], [480, 700, 540, 760])
        self.assertEqual(pages[2]['extraction']['visual_review']['images'][0]['display_bbox'], [90, 280, 130, 300])
        self.assertTrue(all('USD 5000' in p['text'] for p in pages))
        self.assertEqual(assess_pages(pages)['status'], 'quality_review')
        self.assertFalse(assess_pages([pages[1]])['review_reasons'])

    def test_body_image_and_wrong_hidden_layer_are_not_mistaken_for_complete_text(self):
        for kind in ('body_image', 'hidden_layer'):
            pages = extract_pages(kind+'.pdf', self.pdfs[kind])
            self.assertNotIn('5000', pages[0]['text'])
            self.assertEqual(pages[0]['extraction']['method'], 'native_pdf')
            self.assertEqual(assess_pages(pages)['status'], 'quality_review')
            self.assertIn('pdf_images_or_ocr_layer_unverified', assess_pages(pages)['review_reasons'])
        self.assertIn('USD 500', extract_pages('hidden.pdf', self.pdfs['hidden_layer'])[0]['text'])

    def test_unpainted_resource_does_not_weaken_existing_image_risk(self):
        from pypdf import PdfWriter
        from pdf_fixtures import image, page
        writer = PdfWriter()
        page(writer, 'SYNTHETIC native USD 5000.', objects={'/Unused':image(writer)})
        output = io.BytesIO(); writer.write(output)
        pages = extract_pages('unused.pdf', output.getvalue())
        self.assertEqual(pages[0]['extraction']['visual_review']['images'], [])
        self.assertIn('pdf_images_or_ocr_layer_unverified', assess_pages(pages)['review_reasons'])
        self.assertEqual(assess_pages(pages)['status'], 'quality_review')

    def test_rotation_crop_and_repeated_nested_forms_have_page_display_bounds(self):
        data = locate_images(self.pdfs['transforms'], 1)[0]
        self.assertEqual(data['status'], 'located')
        self.assertEqual(data['display_size'], [730, 540])
        self.assertEqual([x['display_bbox'] for x in data['images']],
                         [[570, 80, 610, 130], [210, 175, 220, 195], [410, 375, 420, 395]])

    def test_limits_and_locator_failure_never_become_mechanical_pass(self):
        for options in ({'max_objects':1}, {'max_images':1}, {'max_depth':1}):
            name = 'transforms' if 'max_depth' in options else 'mixed'
            count = 1 if name == 'transforms' else 3
            result = locate_images(self.pdfs[name], count, **options)
            self.assertEqual(result[0]['status'], 'incomplete')
        self.assertEqual(locate_images(b'invalid', 2), [
            {'method':'pdfium_page_objects_v1','status':'unavailable','images':[]}] * 2)
        with patch('app.pdf_layout.locate_images', return_value=[{'status':'unavailable','images':[]}]*3):
            report = assess_pages(extract_pages('mixed.pdf', self.pdfs['mixed']))
        self.assertEqual(report['status'], 'quality_review')
        self.assertIn('pdf_visual_locations_incomplete', report['review_reasons'])

    def test_metadata_belongs_to_exact_parse_and_report_and_never_changes_evidence_text(self):
        pages = extract_pages('mixed.pdf', self.pdfs['mixed'])
        before = assess_pages(pages)
        self.assertEqual(before['units'][0]['visual_review'], pages[0]['extraction']['visual_review'])
        original_text = pages[0]['text']
        pages[0]['extraction']['visual_review']['images'][0]['display_bbox'][0] += 1
        after = assess_pages(pages)
        self.assertNotEqual(before['parsed_sha256'], after['parsed_sha256'])
        self.assertNotEqual(before['report_sha256'], after['report_sha256'])
        self.assertEqual(original_text, pages[0]['text'])

    def test_rendered_ocr_input_remains_a_complete_png_and_size_limit_is_explicit(self):
        with Image.open(io.BytesIO(render_page(self.pdfs['mixed'], 0))) as rendered:
            self.assertEqual(rendered.size, (900, 1200))
            self.assertEqual(rendered.format, 'PNG')
        from pypdf import PdfWriter
        writer = PdfWriter(); writer.add_blank_page(width=5000, height=5000)
        output = io.BytesIO(); writer.write(output)
        with self.assertRaisesRegex(ValueError, 'page_too_large'):
            render_page(output.getvalue(), 0)
