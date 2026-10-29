"""Offline complex-row image evidence through the existing SDK and DB adapter.

The visual/SDK responses are isolated fixtures, not model accuracy evidence.
No task endpoint is used, and socket connections are forbidden in this suite.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.business_review.parsing_refresh import apply_document
from app.database import Base
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.parsing.pipeline import resolve_parse_fields
from app.parsing.structured import extract_structures


class StructureImagePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.network = patch('socket.socket.connect', side_effect=AssertionError('OFFLINE_NETWORK_BLOCKED'))
        self.network.start()
        self.addCleanup(self.network.stop)

    def test_unlocated_structure_rows_reach_sdk_and_survive_database_reopen(self):
        for mode in ('empty_ocr', 'wrong_ocr'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                image = b'isolated-structure-image-' + mode.encode('ascii')
                image_sha = hashlib.sha256(image).hexdigest()
                fake_box = [.12, .24, .76, .38]
                source = Page(1, 100, 100, image, [] if mode == 'empty_ocr' else [
                    Block('p1wrong', 'wrong OCR amount: 9007199254740993.02',
                          [.1, .5, .8, .6], .99, 'native')])
                values = dict(facility_name='Revolving Facility',
                              amount='9007199254740993.01', currency='USD')
                row = dict(values, cell_sources={
                    key: dict(page=1, raw_value=value, block_ids=[], bbox=fake_box)
                    for key, value in values.items()})
                calls = []

                class Visual:
                    def extract_records(self, pages, spec, *, focus_page):
                        calls.append((spec['key'], focus_page, [p.number for p in pages]))
                        return dict(records=[deepcopy(row)] if spec['key'] == 'facility_limits' else [],
                                    complete=True)

                fields, attempts = extract_structures([source], Visual(), ParserSettings(
                    _env_file=None, vision_image_enabled=True,
                    max_structure_calls=6, max_vision_pages_per_call=2), lambda **_: None)
                limits = next(field for field in fields if field['key'] == 'facility_limits')
                self.assertTrue(any(key == 'facility_limits' for key, _, _ in calls))
                self.assertTrue(attempts)
                # The source was read, but has neither independently grounded OCR
                # nor a known chapter scope; the SDK must still receive its rows.
                self.assertIsNone(limits['value'])
                self.assertEqual(limits['status'], 'needs_review')
                self.assertEqual(len(limits['row_results']), 1)
                result = limits['row_results'][0]
                self.assertEqual(result['value']['amount'], values['amount'])
                evidence = result['cells']['amount']['sources'][0]
                self.assertEqual(evidence['page'], 1)
                self.assertEqual(evidence['method'], 'vision_image')
                self.assertEqual(evidence['text_origin'], 'model_transcription')
                self.assertEqual(evidence['image_sha256'], image_sha)
                self.assertIsNone(evidence['bbox'])
                self.assertIsNone(evidence['block_id'])

                receipt = dict(parse_run_id='offline-structure', documents=[dict(
                    doc_code='FOL1', type_code='FACILITY_LETTER', source_sha256='isolated-source-sha',
                    pdf_file='isolated-facility.pdf', page_count=1, fields=fields,
                    pages=[dict(number=1, text='')], issues=[])])
                received = []

                def sdk(operation, payload):
                    self.assertEqual(operation, 'field_resolution')
                    received.append(deepcopy(payload))
                    field = next(f for f in payload['documents'][0]['fields']
                                 if f['key'] == 'facility_limits')
                    self.assertIsNone(field['value'])
                    self.assertTrue(field['issues'])
                    self.assertEqual(field['row_results'], limits['row_results'])
                    self.assertIn('model transcription', payload['field_evidence_instruction'])
                    refs = [dict(doc_code='FOL1', **deepcopy(evidence)),
                            # A model cannot manufacture a locator by repeating
                            # coordinates it put in its original row response.
                            dict(doc_code='FOL1', page=1, bbox=fake_box,
                                 text='invented model locator')]
                    return dict(items=[dict(
                        id=item['id'], value=[deepcopy(result['value'])]
                        if item['definition']['key'] == 'facility_limits' else None,
                        value_origin='ai', verification_status='needs_review', confidence=None,
                        reason='Offline fixture selects the visible facility row',
                        reminder='Image transcription; OCR scope and location unavailable',
                        evidence_refs=refs if item['definition']['key'] == 'facility_limits' else [])
                        for item in payload['items']], model_trace=[dict(route='offline_stub')])

                resolved = resolve_parse_fields(receipt, sdk)
                self.assertEqual(len(received), 1)
                self.assertEqual(resolved['field_resolution']['errors'], [])
                document = resolved['documents'][0]
                machine = next(f for f in document['fields'] if f['key'] == 'facility_limits')
                self.assertEqual(machine['value'][0]['amount'], values['amount'])
                self.assertEqual(machine['value_origin'], 'ai')
                self.assertEqual(machine['verification_status'], 'needs_review')
                self.assertIsNone(machine['source'])
                self.assertEqual(machine['location_status'], 'unavailable')
                self.assertTrue(all(ref.get('bbox') is None for ref in machine['evidence_refs']))
                self.assertEqual(machine['row_results'], limits['row_results'])
                self.assertIsNone(next(f for f in receipt['documents'][0]['fields']
                                       if f['key'] == 'facility_limits')['value'])

                # JSON round trip mirrors the receipt boundary before the
                # production persistence adapter writes a disposable SQLite DB.
                parsed = json.loads(json.dumps(document))
                engine = create_engine('sqlite:///' + (Path(folder) / 'isolated.db').as_posix())
                try:
                    Base.metadata.create_all(engine)
                    with Session(engine) as db:
                        task = models.ReviewTask(task_code='offline-structure-' + mode,
                                                 borrower='isolated', drawdown_currency='USD')
                        doc = models.Document(task=task, doc_code='FOL1',
                            type_code=models.DocumentType.FACILITY_LETTER,
                            pdf_file=parsed['pdf_file'], field_sources={},
                            fields={'_parsing': {'source_sha256': parsed['source_sha256'], 'fields': {}}})
                        db.add(task)
                        db.flush()
                        self.assertTrue(apply_document(doc, parsed, actor_id=0))
                        db.commit()
                        identity = doc.id
                    with Session(engine) as db:
                        saved = db.get(models.Document, identity)
                        self.assertEqual(saved.fields['facility_limits'][0]['amount'], values['amount'])
                        self.assertNotIn('facility_limits', saved.field_sources)
                        audit = saved.fields['_parsing_current']['fields']['facility_limits']
                        persisted = audit['machine']
                        self.assertNotEqual(audit['status'], 'confirmed')
                        self.assertEqual(persisted['verification_status'], 'needs_review')
                        self.assertEqual(persisted['value_origin'], 'ai')
                        self.assertEqual(persisted['row_results'], limits['row_results'])
                        self.assertEqual(persisted['evidence_refs'][0]['image_sha256'], image_sha)
                        self.assertEqual(persisted['evidence_refs'][0]['text'], evidence['text'])
                        self.assertIsNone(persisted['evidence_refs'][0]['bbox'])
                finally:
                    engine.dispose()


if __name__ == '__main__':
    unittest.main()
