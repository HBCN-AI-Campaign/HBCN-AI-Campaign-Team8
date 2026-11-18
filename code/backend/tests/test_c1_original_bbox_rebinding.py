"""Offline geometry regressions: no PDF reads, SDK, OCR or task mutations."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client, Question, _annotate_evidence_refs, decide


SHA = 'a' * 64
QUOTE = 'We confirm that no event of default has occurred.'
BOX = [0.15, 0.22, 0.87, 0.25]


class OriginalBBoxRebindingTests(unittest.TestCase):
    def document(self):
        block = {'block_id': 'p3b5', 'page': 3, 'text': QUOTE,
                 'method': 'textin_sdk', 'bbox': BOX[:]}
        return {'doc_code': 'DD-01', 'doc_id': 10, 'pdf_file': '/frozen/dd.pdf',
                'source_sha256': SHA, 'fields': {'commitment': QUOTE},
                'source_context': {'source_sha256': SHA, 'pages': [
                    {'page': 3, 'block_id': 'stored-page:sha:p3', 'method': 'stored_ocr',
                     'text': '2. We confirm that:\n' + QUOTE + '\nOther condition.'}]},
                'machine_fields': {'commitment': {'candidates': [
                    {'method': 'ocr_semantic', 'evidence': [block]},
                    {'method': 'vision', 'evidence': [deepcopy(block)]}]}}}

    def ref(self, **extra):
        return {'doc_code': 'DD-01', 'page': 3, 'field_key': 'commitment',
                'text': QUOTE, **extra}

    def annotate(self, document=None, ref=None):
        return _annotate_evidence_refs([ref or self.ref()], [document or self.document()])[0]

    def assert_page_only(self, document, ref=None):
        row = self.annotate(document, ref)
        self.assertEqual(row['verification_status'], 'verified')
        self.assertEqual(row['page'], 3)
        self.assertIsNone(row.get('bbox'))
        self.assertNotIn('bbox', row['source'])

    def test_restores_unique_original_block_box_not_model_report_and_keeps_inputs(self):
        doc = self.document()
        ref = self.ref(bbox=[0, 0, 1, 1], source_sha256='b' * 64,
                       source={'bbox': [0, 0, 1, 1], 'pdf_file': '/other.pdf'})
        before = deepcopy((doc, ref))
        row = self.annotate(doc, ref)
        self.assertEqual(row['bbox'], BOX)
        self.assertEqual(row['source']['bbox'], BOX)
        self.assertEqual(row['source']['source_sha256'], SHA)
        self.assertEqual(row['source']['pdf_file'], doc['pdf_file'])
        self.assertIn('/other.pdf', row['reported_locator_json'])
        self.assertEqual((doc, ref), before)

    def test_missing_page_is_resolved_from_the_same_frozen_original(self):
        ref = self.ref()
        ref.pop('page')
        row = self.annotate(ref=ref)
        self.assertEqual(row['page'], 3)
        self.assertEqual(row['bbox'], BOX)

    def test_repeated_quote_or_conflicting_original_boxes_do_not_choose_one(self):
        doc = self.document()
        doc['source_context']['pages'][0]['text'] += '\n' + QUOTE
        self.assert_page_only(doc)
        for change in ({'block_id': 'p3b6', 'bbox': [.15, .3, .87, .35]},
                       {'bbox': [.15, .3, .87, .35]}):
            doc = self.document()
            doc['machine_fields']['commitment']['candidates'][1]['evidence'][0].update(change)
            self.assert_page_only(doc)

    def test_missing_or_foreign_source_sha_keeps_page_only(self):
        for change in ('missing', 'different', 'source_issue', 'page_sha', 'no_full_page'):
            doc = self.document()
            if change == 'missing':
                doc.pop('source_sha256')
            elif change == 'different':
                doc['source_context']['source_sha256'] = 'b' * 64
            elif change == 'source_issue':
                doc['source_context']['source_issue'] = 'ORIGINAL_SOURCE_MISMATCH'
            elif change == 'page_sha':
                doc['source_context']['pages'][0]['source_sha256'] = 'b' * 64
            else:
                doc['source_context']['pages'] = []
            self.assert_page_only(doc)

    def test_foreign_block_or_parent_identity_cannot_supply_coordinates(self):
        for place in ('block', 'candidate'):
            doc = self.document()
            candidates = doc['machine_fields']['commitment']['candidates']
            candidates[:] = candidates[:1]
            target = candidates[0]['evidence'][0] if place == 'block' else candidates[0]
            target['source_sha256'] = 'b' * 64
            self.assert_page_only(doc)

    def test_field_working_value_source_and_ai_evidence_refs_cannot_supply_box(self):
        doc = self.document()
        block = doc['machine_fields']['commitment']['candidates'][0]['evidence'][0]
        doc['machine_fields']['commitment'] = {'value': deepcopy(block),
            'source': deepcopy(block), 'evidence_refs': [deepcopy(block)]}
        doc['sources'] = {'commitment': deepcopy(block)}
        self.assert_page_only(doc)

    def test_bad_geometry_wrong_page_and_visual_transcription_are_not_rebound(self):
        changes = [{'bbox': [0, 0, 500, 500]}, {'bbox': [0.8, .2, .1, .3]},
                   {'bbox': [0, 0, float('nan'), .3]}, {'page': 4},
                   {'method': 'vision_image', 'text_origin': 'model_transcription'}]
        for change in changes:
            with self.subTest(change=change):
                doc = self.document()
                for candidate in doc['machine_fields']['commitment']['candidates']:
                    candidate['evidence'][0].update(change)
                self.assert_page_only(doc)

    def test_original_table_box_remains_coarse_without_inventing_cell_geometry(self):
        doc = self.document()
        for candidate in doc['machine_fields']['commitment']['candidates']:
            candidate['evidence'][0]['bbox'] = [.04, .09, .92, .91]
        self.assertEqual(self.annotate(doc)['bbox'], [.04, .09, .92, .91])

    def test_unverified_quote_and_model_visual_ref_cannot_get_ocr_box(self):
        for ref in (self.ref(text='Invented condition'),
                    self.ref(method='vision_image', text_origin='model_transcription')):
            row = self.annotate(ref=ref)
            self.assertEqual(row['verification_status'], 'unverified')
            self.assertIsNone(row.get('bbox'))
            self.assertNotIn('bbox', row['source'])

    def test_normal_sdk_result_annotates_top_level_and_subrule_references(self):
        doc = self.document()
        item = {'id': 'R1', 'status': 'pass', 'reason': 'Condition is stated.',
                'evidence_refs': [self.ref()], 'subrule_results': [{'seq': 1,
                    'status': 'pass', 'reason': 'Condition is stated.', 'evidence_refs': [self.ref()]}]}
        state = {'documents': [doc], 'rules': [{'rule_id': 'R1',
                 'source_definition': {'sub_rules': [{'seq': 1}]}}]}
        with patch('app.business_review.c1.run_business_analysis', return_value={'items': [item]}) as sdk:
            row = decide(json.dumps(state), [Question('R1', 'Check condition')], C1Client())['items']['R1']
        sdk.assert_called_once()
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(row['evidence_refs'][0]['bbox'], BOX)
        self.assertEqual(row['subrule_results'][0]['evidence_refs'][0]['source']['bbox'], BOX)


if __name__ == '__main__':
    unittest.main()
