"""Explicit field citations select frozen OCR occurrences, never matching by value."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client, Question, _annotate_evidence_refs, decide


class SelectedFieldGeometryTests(unittest.TestCase):
    def document(self):
        cells = [dict(cell_id=identity, text='AB',
                      coordinates=[left,.3,left+.1,.3,left+.1,.4,left,.4])
                 for identity, left in [('other', .1), ('selected', .6)]]
        block = dict(page=1, block_id='b', method='textin_sdk', text='AB AB',
                     source_geometry=dict(version='textin-geometry/1', element_id='e', cells=cells))
        return dict(doc_id=54, doc_code='PI', pdf_file='/frozen/pi.pdf', source_sha256='a'*64,
                    fields={'amount': 'AB', 'other': 'AB'},
                    sources={'amount': dict(page=1, source_sha256='a'*64, block_id='b',
                                            element_id='e', cell_id='selected', text_range=[0,2],
                                            bbox=[0,0,1,1])},
                    source_context=dict(source_sha256='a'*64, pages=[
                        dict(page=1, method='stored_ocr', text='AB AB', blocks=[block])]))

    def annotate(self, doc=None, **ref):
        return _annotate_evidence_refs([dict(doc_code='PI', page=1, text='AB', **ref)],
                                       [doc or self.document()])[0]

    def test_explicit_field_revalidates_selected_cell_not_first_or_saved_box(self):
        doc = self.document()
        before = deepcopy(doc)
        row = self.annotate(doc, field_key='amount')
        self.assertEqual(row['cell_id'], 'selected')
        self.assertEqual(row['text_range'], [0,2])
        self.assertEqual(row['bbox'], [.6,.3,.7,.4])
        self.assertEqual(doc, before)
        self.assertEqual(self.annotate(field_key='amount',cell_id=None)['cell_id'], 'selected')

    def test_missing_or_other_field_never_infers_from_equal_values(self):
        for ref in ({}, {'field_key':'other'}, {'field_key':'missing'}):
            row = self.annotate(**ref)
            self.assertIsNone(row.get('bbox'))
            self.assertNotIn('cell_id', row)
        doc = self.document()
        doc['sources'] = [{'text':'AB', 'cell_id':'selected'}]
        self.assertIsNone(self.annotate(doc, field_key='amount').get('bbox'))

    def test_foreign_or_visual_selected_source_cannot_supply_selector(self):
        for update in ({'source_sha256':'b'*64}, {'doc_id':55}, {'doc_code':'OTHER'},
                       {'pdf_file':'/other.pdf'}, {'page':2}, {'source_sha256':None},
                       {'method':'vision_image'}, {'text_origin':'model_transcription'}):
            with self.subTest(update=update):
                doc = self.document()
                doc['sources']['amount'].update(update)
                self.assertIsNone(self.annotate(doc, field_key='amount').get('bbox'))

    def test_wrong_quote_range_or_conflicting_explicit_selector_gets_no_box(self):
        row = _annotate_evidence_refs([dict(doc_code='PI',page=1,text='Invented',field_key='amount')],
                                       [self.document()])[0]
        self.assertEqual(row['verification_status'], 'unverified')
        self.assertIsNone(row.get('bbox'))
        doc = self.document()
        doc['sources']['amount']['text_range'] = [1,2]
        self.assertIsNone(self.annotate(doc, field_key='amount').get('bbox'))
        self.assertIsNone(self.annotate(field_key='amount',block_id='foreign').get('bbox'))
        self.assertIsNone(self.annotate(field_key='amount',source_sha256='b'*64).get('bbox'))

    def test_explicit_cell_without_field_and_other_document_stay_independent(self):
        self.assertEqual(self.annotate(cell_id='other')['cell_id'], 'other')
        self.assertEqual(self.annotate(field_key='amount',cell_id='other')['cell_id'], 'other')
        doc = self.document()
        other = deepcopy(doc)
        other.update(doc_id=55,doc_code='OTHER',pdf_file='/other.pdf',source_sha256='b'*64)
        other['sources'] = {}
        other['source_context']['source_sha256'] = 'b'*64
        row = _annotate_evidence_refs([dict(doc_code='OTHER',page=1,text='AB',field_key='amount')],
                                       [doc,other])[0]
        self.assertIsNone(row.get('bbox'))

    def test_normal_sdk_top_and_subrule_keep_field_key_and_rebind(self):
        ref = dict(doc_code='PI',page=1,text='AB',field_key='amount')
        result = dict(id='R1',status='pass',reason='Compared.',evidence_refs=[ref],
                      subrule_results=[dict(seq=1,status='pass',reason='Compared.',evidence_refs=[ref])])
        state = dict(documents=[self.document()],rules=[dict(rule_id='R1',
                     source_definition=dict(sub_rules=[dict(seq=1)]))])
        with patch('app.business_review.c1.run_business_analysis', return_value={'items':[result]}) as sdk:
            row = decide(json.dumps(state),[Question('R1','Check')],C1Client())['items']['R1']
        sdk.assert_called_once()
        sent = sdk.call_args.args[1]['documents'][0]
        self.assertEqual(sent['sources']['amount']['cell_id'], 'selected')
        self.assertNotIn('source_geometry', json.dumps(sent))
        for ref in (row['evidence_refs'][0],row['subrule_results'][0]['evidence_refs'][0]):
            self.assertEqual(ref['cell_id'], 'selected')
            self.assertEqual(ref['field_key'], 'amount')

    def test_review_prompt_and_dto_preserve_explicit_original_anchor_pointer(self):
        from app.assistant_business import _business_instructions, _RuleItem, _normalize
        ref = dict(doc_code='PI',page=1,text='AB',field_key='amount',cell_id='selected')
        row = _RuleItem.model_validate(dict(id='R1',reason='Compared.',status='pass',evidence_refs=[ref]))
        self.assertEqual(row.model_dump()['evidence_refs'], [ref])
        self.assertIn('actual field_key', _business_instructions('rule_review'))
        normalized = _normalize('rule_review', {'items':[{'id':'R1'}]},
                                {'items':[row.model_dump()]}, [])
        self.assertEqual(normalized['items'][0]['evidence_refs'], [ref])


if __name__ == '__main__':
    unittest.main()
