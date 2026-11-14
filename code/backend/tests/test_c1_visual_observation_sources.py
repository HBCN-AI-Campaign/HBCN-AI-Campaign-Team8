"""Synthetic source contracts: no model, image, OCR service or case writes."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.business_review.c1 import (
    C1Client, Question, _annotate_evidence_refs, _evidence_refs_supported, decide,
)


class VisualObservationSourceTests(unittest.TestCase):
    def document(self, *, ocr=False):
        record = {'text': 'Selected option', 'page': 1, 'label': 'rate',
                  'source_sha256': 'a' * 64, 'image_sha256': 'b' * 64,
                  'method': 'vision_image', 'text_origin': 'model_transcription',
                  'reason': 'The marked option is selected.'}
        return {'doc_code': 'DOC', 'fields': {'rate': None},
                'source_context': {'source_sha256': 'a' * 64,
                                   'visual_observations': [record, {**record, 'label': 'other'}]},
                'sources': ({'rate': {'text': 'Selected option', 'page': 1,
                                     'block_id': 'p1b1', 'method': 'textin_sdk'}} if ocr else {})}

    def ref(self, **extra):
        return {'doc_code': 'DOC', 'page': 1, 'text': 'Selected option',
                'source_kind': 'model_visual_observation', **extra}

    def test_authorized_visual_record_supports_without_OCR(self):
        document = self.document()
        original = deepcopy(document)
        self.assertTrue(_evidence_refs_supported([self.ref()], [document]))
        annotated = _annotate_evidence_refs([self.ref(bbox=[0, 0, 1, 1])], [document])[0]
        self.assertEqual(annotated['verification_scope'], 'model_observation_record')
        self.assertEqual(annotated['source_kind'], 'model_visual_observation')
        self.assertEqual(annotated['verification_status'], 'verified')
        self.assertEqual(annotated['page'], 1)
        self.assertIsNone(annotated['bbox'])
        self.assertEqual(len(annotated['visual_observation_records']), 2)
        self.assertEqual(document, original)

    def test_no_record_cannot_borrow_identical_OCR(self):
        document = self.document(ocr=True)
        document['source_context']['visual_observations'] = []
        self.assertFalse(_evidence_refs_supported([self.ref()], [document]))
        self.assertEqual(_annotate_evidence_refs([self.ref()], [document])[0]['verification_status'], 'unverified')

    def test_wrong_document_cannot_borrow_identical_OCR(self):
        other = self.document(ocr=True)
        other['doc_code'] = 'OTHER'
        other['source_context']['visual_observations'] = []
        self.assertFalse(_evidence_refs_supported([self.ref(doc_code='OTHER')], [self.document(), other]))

    def test_reason_or_paraphrase_is_not_a_literal_observation(self):
        for text in ('The marked option is selected.', 'Chosen option', 'selected option'):
            with self.subTest(text=text):
                self.assertFalse(_evidence_refs_supported([self.ref(text=text)], [self.document()]))

    def test_existing_identity_and_record_boundaries_remain(self):
        for changes in ({'page': None}, {'page': 0}, {'page': True}, {'page': 2},
                        {'field_key': 'missing'}, {'doc_code': 'MISSING'}):
            with self.subTest(changes=changes):
                self.assertFalse(_evidence_refs_supported([self.ref(**changes)], [self.document()]))
        for key, value in (('source_sha256', 'c' * 64), ('image_sha256', ''),
                           ('method', 'pdf_text'), ('text_origin', 'native_text')):
            with self.subTest(record_key=key):
                document = self.document(ocr=True)
                for record in document['source_context']['visual_observations']:
                    record[key] = value
                self.assertFalse(_evidence_refs_supported([self.ref()], [document]))

    def test_each_explicit_visual_marker_uses_same_source_contract(self):
        for marker in ({'source_kind': 'model_visual_observation'},
                       {'text_origin': 'model_transcription'}, {'method': 'vision_image'}):
            ref = {k: v for k, v in self.ref().items() if k != 'source_kind'}
            ref.update(marker)
            self.assertTrue(_evidence_refs_supported([ref], [self.document()]))
            document = self.document(ocr=True)
            document['source_context']['visual_observations'] = []
            self.assertFalse(_evidence_refs_supported([ref], [document]))

    def test_unmarked_OCR_path_does_not_borrow_visual_records(self):
        ref = {k: v for k, v in self.ref().items() if k != 'source_kind'}
        self.assertTrue(_evidence_refs_supported([ref], [self.document(ocr=True)]))
        self.assertFalse(_evidence_refs_supported([ref], [self.document()]))
        self.assertEqual(_annotate_evidence_refs([ref], [self.document(ocr=True)])[0]['source_kind'], 'original_ocr_quote')

    def test_normal_consumer_keeps_raw_reason_and_reports_missing_source(self):
        state = {'documents': [self.document()], 'rules': [{'rule_id': 'r'}]}
        item = {'id': 'r', 'status': 'pass', 'reason': 'Model business interpretation.',
                'evidence_refs': [self.ref(text='The marked option is selected.')]}
        original = deepcopy(item)
        with patch('app.business_review.c1.run_business_analysis', return_value={'items': [item]}):
            row = decide(json.dumps(state), [Question('r', 'Synthetic rule')], C1Client())['items']['r']
        self.assertEqual(item, original)
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(row['reason'], original['reason'])
        self.assertIn('unsupported_evidence', [d['code'] for d in row['analysis_diagnostics']])
