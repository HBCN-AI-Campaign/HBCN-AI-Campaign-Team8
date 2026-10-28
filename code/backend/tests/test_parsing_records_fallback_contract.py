"""Offline regression for visual record extraction when OCR/layout is incomplete."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.parsing.pipeline import ParsingPipeline
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.records import validate_record
from app.parsing.structured import extract_structures
from app.parsing.terms import extract_terms


def blank_page(number=1):
    return Page(number, 100, 100, b'synthetic-page-' + bytes([number]), [], needs_ocr=False)


def unheaded_page(number=1):
    page = blank_page(number)
    page.blocks = [Block(f'p{number}b0', 'ordinary OCR text', [.1, .1, .5, .2], .99, 'native')]
    return page


class RecordFallbackContractTests(unittest.TestCase):
    def test_empty_ocr_blocks_still_send_image_to_record_provider(self):
        page = blank_page()
        requests = []

        def respond(request):
            body = json.loads(request.content)
            requests.append(body)
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': json.dumps({'records': [], 'complete': False})}}]})

        cfg = ParserSettings(_env_file=None, vision_base_url='https://model.example/v1',
            vision_api_key='offline', vision_model='qwen3.8-flash', vision_image_enabled=True)
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            result = OpenAICompatibleVisionProvider(cfg, client).extract_records(
                [page], {'key': 'borrowers'}, focus_page=1)
        self.assertEqual(result, {'records': [], 'complete': False})
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]['model'], 'qwen3.8-flash')
        self.assertTrue(any(item['type'] == 'image_url'
            for item in requests[0]['messages'][1]['content']))

    def test_missing_ocr_headings_leave_visual_attempts_and_review_state(self):
        class Model:
            def __init__(self):
                self.calls = []

            def extract_records(self, pages, spec, *, focus_page):
                self.calls.append((spec['key'], focus_page, [p.number for p in pages]))
                return {'records': [], 'complete': False}

        pages = [unheaded_page()]
        cfg = ParserSettings(_env_file=None)
        for extract, key in ((extract_structures, 'borrowers'),
                             (extract_terms, 'facility_terms')):
            with self.subTest(key=key):
                model = Model()
                result = extract(pages, model, cfg, lambda **event: None)
                field = next(f for f in result[0] if f['key'] == key) if key == 'borrowers' else result[0]
                self.assertEqual(field['status'], 'needs_review')
                self.assertTrue(any(call[0] == key for call in model.calls))
                self.assertTrue(any(attempt['key'] == key for attempt in result[1]))

    def test_contract_without_native_table_still_tries_visual_line_items(self):
        pages = [unheaded_page(1), unheaded_page(2)]

        class Model:
            def __init__(self):
                self.record_calls = []

            def extract(self, pages, type_code, specs, *, visual):
                return []

            def extract_records(self, pages, spec, *, focus_page):
                self.record_calls.append((spec['key'], focus_page))
                return {'records': [], 'complete': False}

        cfg = ParserSettings(_env_file=None, regional_retry_pages=0,
            visual_correction_fields=0)
        model = Model()
        scope = {'status': 'not_detected', 'regions': [], 'rows': [],
                 'description_sources': [], 'issues': []}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'contract.pdf'
            path.write_bytes(b'synthetic-pdf')
            with patch('app.parsing.pipeline.prepare', return_value=pages), \
                 patch('app.parsing.goods_tables.native_goods_scope', return_value=scope):
                result = ParsingPipeline(cfg, semantic=model).parse_document(
                    path, path.name, type_code='COMMERCIAL_CONTRACT')
        self.assertTrue(any(key == 'line_items' for key, _ in model.record_calls))
        field = next(f for f in result['fields'] if f['key'] == 'line_items')
        self.assertEqual(field['status'], 'needs_review')

    def test_unanchored_visual_row_has_image_provenance_without_coordinates(self):
        page = blank_page()
        row = {'facility_name': 'Alpha Ltd', 'amount': '1000000', 'currency': 'USD',
               'cell_sources': {
                   'facility_name': {'raw_value': 'Alpha Ltd', 'block_ids': [], 'page': 1,
                                     'bbox': [.1, .1, .9, .2]},
                   'amount': {'raw_value': 'USD1,000,000', 'block_ids': [], 'page': 1},
                   'currency': {'raw_value': 'USD', 'block_ids': [], 'page': 1}}}
        result = validate_record(row, 'facility_limits', [page])
        self.assertEqual(result['status'], 'needs_review')
        self.assertIsNotNone(result['value'])
        self.assertTrue(all(source.get('bbox') is None
            for cell in result['cells'].values() for source in cell['sources']))
        sources = [source for cell in result['cells'].values() for source in cell['sources']]
        self.assertTrue(any(source.get('method') == 'vision_image'
            and source.get('page') == 1
            and source.get('image_sha256') == hashlib.sha256(page.image).hexdigest()
            for source in sources))


if __name__ == '__main__':
    unittest.main()
