"""Offline wire/provenance checks; synthetic replies do not prove recognition accuracy."""
import base64
from copy import deepcopy
import hashlib
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch

import httpx
from PIL import Image

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, InlineObject, Page, ParseError
from app.parsing.pipeline import ParsingPipeline, resolve, resolve_parse_fields, validate_candidate
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.registry import FIELDS


SPEC = next(s for s in FIELDS['DRAWDOWN_INSTRUCTION'] if s['key'] == 'commitment')


def page(number):
    buf = BytesIO()
    Image.new('RGB', (100, 80), (number, 0, 0)).save(buf, format='PNG')
    return Page(number, 100, 80, buf.getvalue(), [
        Block(f'p{number}b0', '[synthetic condition/ new/ongoing', [.1, .2, .8, .4], .99, 'fixture'),
        Block(f'p{number}b1', 'preserved source order', None, None, 'fixture', 'EVIDENCE_BBOX_MISSING')],
        inline_objects=[InlineObject(f'c{number}', 'checkbox', [.1, .1, .2, .2], f'p{number}b0', [0, 1])])


def config(**changes):
    return ParserSettings(_env_file=None, vision_base_url='https://offline.invalid/v1',
        vision_api_key='offline', vision_model='qwen3.8-flash', vision_image_enabled=True,
        max_pixels=8000, **changes)


def old_candidate(p):
    return validate_candidate(dict(key=SPEC['key'], value=p.blocks[0].text, raw_value=p.blocks[0].text,
        block_ids=[p.blocks[0].id], page=p.number, visual_state='ambiguous'), SPEC, [p], 'vision')


def reply(number):
    # A fabricated OCR id/bbox in a reply cannot create image evidence geometry.
    return dict(key=SPEC['key'], value='[synthetic condition] new/ongoing',
        raw_value='[synthetic condition] new/ongoing', page=number,
        block_ids=[f'p{number}b0'], bbox=[.1, .2, .8, .4], visual_state='clear')


class IndependentPixelsTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex', 'socket.create_connection'):
            guard = patch(target, side_effect=AssertionError('OFFLINE_NETWORK_BLOCKED'))
            guard.start()
            self.addCleanup(guard.stop)

    def test_wire_keeps_original_images_and_context_but_excludes_all_ocr_then_sdk_sees_both_sources(self):
        pages = [page(n) for n in (5, 6, 7)]
        before = deepcopy(pages)
        block_identity = pages[1].blocks[0]
        original = old_candidate(pages[1])
        old = deepcopy(original)
        candidates = {SPEC['key']: [original]}
        captures = []

        def handler(request):
            body = json.loads(request.content)
            captures.append(body)
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': json.dumps({'fields': [reply(6)]})}}]})

        ocr = Mock()
        ocr.analyze.side_effect = AssertionError('Must not repeat OCR')
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            provider = OpenAICompatibleVisionProvider(config(), client)
            attempts = ParsingPipeline(config(), ocr=ocr, semantic=provider)._retry_regions(
                pages, 'DRAWDOWN_INSTRUCTION', [SPEC], candidates)
        self.assertEqual(len(captures), 1)
        content = captures[0]['messages'][1]['content']
        data = json.loads(content[0]['text'])
        self.assertTrue(data['image_only'])
        self.assertEqual([p['page'] for p in data['pages']], [6, 5, 7])
        self.assertTrue(all(p['blocks'] == [] and p['checkbox_objects'] == [] for p in data['pages']))
        images = [base64.b64decode(x['image_url']['url'].split(',', 1)[1]) for x in content if x['type'] == 'image_url']
        self.assertEqual(images, [pages[1].image, pages[0].image, pages[2].image])
        self.assertEqual(pages, before)
        self.assertIs(pages[1].blocks[0], block_identity)
        self.assertEqual(original, old)
        ocr.analyze.assert_not_called()
        self.assertFalse(attempts[0]['ocr_attempted'])
        new = candidates[SPEC['key']][-1]
        self.assertEqual(len(candidates[SPEC['key']]), 2)
        self.assertEqual(new['block_ids'], [])
        self.assertIsNone(new['source'])
        self.assertNotIn('EVIDENCE_REBOUND', new['issues'])
        self.assertEqual(new['evidence'], [dict(block_id=None, page=6, bbox=None,
            text=reply(6)['raw_value'], score=None, method='vision_image', text_origin='model_transcription',
            image_sha256=hashlib.sha256(pages[1].image).hexdigest())])
        self.assertIn('IMAGE_TRANSCRIPTION_UNVERIFIED', new['issues'])
        self.assertFalse(new['ocr_sources_in_visual_request'])
        expected_sources = [dict(block_id=b.id, page=p.number, bbox=b.bbox, text=b.text,
            method=b.method, score=b.score) for p in pages for b in p.blocks]
        self.assertEqual(new['ocr_sources'], expected_sources)
        self.assertIsNot(new['ocr_sources'][2]['bbox'], pages[1].blocks[0].bbox)
        field = resolve(SPEC, candidates[SPEC['key']])
        receipt = dict(documents=[dict(doc_code='DD-01', type_code='DRAWDOWN_INSTRUCTION',
            source_sha256='a' * 64, page_count=7, fields=[field])])
        receipt_before = deepcopy(receipt)
        sdk_inputs = []

        def runner(operation, payload):
            self.assertEqual(operation, 'field_resolution')
            sdk_inputs.append(deepcopy(payload))
            return dict(items=[], model_trace=[])

        resolve_parse_fields(receipt, runner=runner)
        sent = next(f for f in sdk_inputs[0]['documents'][0]['fields'] if f['key'] == SPEC['key'])
        self.assertEqual(sent['candidates'], field['candidates'])
        self.assertEqual(sent['candidates'][0]['raw_value'], old['raw_value'])
        self.assertEqual(sent['candidates'][-1]['evidence'], new['evidence'])
        self.assertEqual(sent['candidates'][-1]['ocr_sources'], expected_sources)
        self.assertEqual(receipt, receipt_before)

    def test_single_page_without_enlargement_or_neighbours_still_gets_independent_read(self):
        p = page(1)
        before = deepcopy(p)
        semantic, ocr = Mock(), Mock()
        semantic.extract.return_value = [reply(1)]
        candidates = {SPEC['key']: [old_candidate(p)]}
        attempts = ParsingPipeline(config(), ocr=ocr, semantic=semantic)._retry_regions(
            [p], 'DRAWDOWN_INSTRUCTION', [SPEC], candidates)
        self.assertEqual(len(attempts), 1)
        views = semantic.extract.call_args.args[0]
        self.assertEqual(len(views), 1)
        self.assertIsNot(views[0], p)
        self.assertEqual(views[0].image, p.image)
        self.assertEqual(views[0].blocks, [])
        self.assertEqual(views[0].inline_objects, [])
        self.assertEqual(p, before)
        ocr.analyze.assert_not_called()

    def test_page_budget_and_context_limit_are_preserved(self):
        pages = [page(n) for n in (5, 6, 7)]
        for limit, expected in ((1, [6]), (2, [6, 7]), (3, [6, 5, 7])):
            with self.subTest(limit=limit):
                semantic, ocr = Mock(), Mock()
                semantic.extract.return_value = [reply(6)]
                candidates = {SPEC['key']: [old_candidate(pages[1])]}
                pipeline = ParsingPipeline(config(max_vision_pages_per_call=limit), ocr=ocr, semantic=semantic)
                attempts = pipeline._retry_regions(pages, 'DRAWDOWN_INSTRUCTION', [SPEC], candidates)
                self.assertEqual(attempts[0]['context_pages'], expected)
                self.assertEqual(sorted({r['page'] for r in candidates[SPEC['key']][-1]['ocr_sources']}), sorted(expected))
                semantic.extract.assert_called_once()
                ocr.analyze.assert_not_called()

    def test_settled_and_zero_budget_still_skip_and_failure_does_not_stop_next_page(self):
        pages = [page(5), page(6)]
        semantic, ocr = Mock(), Mock()
        clean = old_candidate(pages[0])
        clean['issues'] = []
        clean['visual_state'] = 'clear'
        pipeline = ParsingPipeline(config(), ocr=ocr, semantic=semantic)
        self.assertEqual(pipeline._retry_regions(pages, 'DRAWDOWN_INSTRUCTION', [SPEC], {SPEC['key']: [clean]}), [])
        pipeline.cfg.regional_retry_pages = 0
        candidates = {SPEC['key']: [old_candidate(p) for p in pages]}
        self.assertEqual(pipeline._retry_regions(pages, 'DRAWDOWN_INSTRUCTION', [SPEC], candidates), [])
        semantic.extract.assert_not_called()
        pipeline.cfg.regional_retry_pages = 2
        pipeline.cfg.max_vision_pages_per_call = 1
        semantic.extract.side_effect = [ParseError('SEMANTIC_REQUEST_FAILED'), [reply(6)]]
        old = deepcopy(candidates[SPEC['key']])
        attempts = pipeline._retry_regions(pages, 'DRAWDOWN_INSTRUCTION', [SPEC], candidates)
        self.assertEqual([a['status'] for a in attempts], ['failed', 'completed'])
        self.assertEqual(candidates[SPEC['key']][:2], old)
        self.assertEqual(len(candidates[SPEC['key']]), 3)
        ocr.analyze.assert_not_called()

    def test_main_joint_extraction_and_record_provider_still_receive_original_ocr(self):
        p = page(6)
        before = deepcopy(p)
        captures = []

        def handler(request):
            body = json.loads(request.content)
            data = json.loads(body['messages'][1]['content'][0]['text'])
            captures.append(data)
            output = {'records': [], 'complete': True} if 'field' in data else {'fields': []}
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': json.dumps(output)}}]})

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            provider = OpenAICompatibleVisionProvider(config(), client)
            provider.extract([p], 'DRAWDOWN_INSTRUCTION', [SPEC], visual=True)
            provider.extract_records([p], {'key': 'borrowers'}, focus_page=6)
        self.assertEqual(len(captures), 2)
        for data in captures:
            self.assertFalse(data['image_only'])
            self.assertEqual([b['id'] for b in data['pages'][0]['blocks']], [b.id for b in p.blocks])
            self.assertEqual(data['pages'][0]['blocks'][0]['text'], p.blocks[0].text)
            self.assertEqual(len(data['pages'][0]['checkbox_objects']), 1)
        self.assertEqual(p, before)


if __name__ == '__main__':
    unittest.main()
