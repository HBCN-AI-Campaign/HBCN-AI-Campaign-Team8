"""Actual T02 failure shapes, without OCR, SDK, file upload or business writes."""
from copy import deepcopy
from unittest import TestCase

from app.parsing.pipeline import _bind_evidence_locations, _set_field_evidence_locations
from app.parsing.source_geometry import cell_source_catalog, locate_quote


class ActualQuoteBindingTests(TestCase):
    def document(self, texts):
        cells=[]
        for n,text in enumerate(texts):
            chars=[dict(index=i,text=c,coordinates=[.1+i*.01,.2,.109+i*.01,.2,.109+i*.01,.3,.1+i*.01,.3])
                   for i,c in enumerate(text)]
            cells.append(dict(cell_id=str(n),text=text,row=n,col=0,
                coordinates=[.1,.2,.8,.2,.8,.3,.1,.3],char_details=chars))
        block=dict(block_id='b',page=1,text='<table>different layout</table>',method='textin_sdk',
            bbox=[0,0,1,1],source_geometry=dict(version='textin-geometry/1',element_id='e',cells=cells))
        return dict(doc_code='PI',source_sha256='a'*64,page_count=1,
                    ocr_text_pages=[dict(page=1,blocks=[block])])

    def test_whitespace_only_layout_maps_to_raw_character_offsets(self):
        d=self.document(['银行代号 KDEXKRSE'])
        refs=_bind_evidence_locations(d,[dict(doc_code='PI',page=1,text='银行代号 KDEX KRSE')])
        self.assertEqual(refs[0]['text_range'],[0,13])
        self.assertEqual(refs[0]['precision'],'character')
        self.assertEqual(refs[0]['citation_status'],'verified')

    def test_changed_visual_characters_do_not_inherit_ocr_geometry(self):
        d=self.document(['KDEXKRSE'])
        refs=_bind_evidence_locations(d,[dict(doc_code='PI',page=1,text='KOEXKRSE')])
        self.assertIsNone(refs[0]['bbox'])
        self.assertNotIn('page',refs[0])
        self.assertEqual(refs[0]['citation_status'],'unverified')

    def test_repeated_whitespace_equivalent_text_still_requires_actual_cell_id(self):
        d=self.document(['AB CD','ABCD'])
        sources=d['ocr_text_pages'][0]['blocks']
        self.assertIsNone(locate_quote(sources,'ABCD',1))
        self.assertEqual(locate_quote(sources,'ABCD',1,{'cell_id':'1'})['text_range'],[0,4])
        self.assertIsNone(locate_quote(sources,'ABCD',1,{'cell_id':'wrong'}))

    def test_only_verified_page_survives_without_unique_box(self):
        d=self.document(['440.00','440.00'])
        d['ocr_text_pages'][0]['blocks'][0]['text']='440.00'
        refs=_bind_evidence_locations(d,[dict(doc_code='PI',page=1,text='440.00')])
        field={'value':'440.00','source':{'cell_id':'stale','block_id':'stale','page':2}}
        _set_field_evidence_locations(field,refs,d)
        self.assertEqual(field['source']['page'],1)
        self.assertIsNone(field['source']['bbox'])
        self.assertNotIn('cell_id',field['source'])
        self.assertEqual(field['location_status'],'unavailable')
        _set_field_evidence_locations(field,[dict(page=1,text='other',citation_status='unverified')],d)
        self.assertIsNone(field['source'])

    def test_source_identity_mismatch_never_gets_geometry(self):
        d=self.document(['AB'])
        for extra in ({'source_sha256':'b'*64},{'doc_code':'OTHER'}):
            ref=dict(page=1,text='AB',**extra)
            self.assertIsNone(_bind_evidence_locations(d,[ref])[0]['bbox'])

    def test_cell_catalog_has_real_ids_and_raw_text_without_character_payload(self):
        d=self.document(['440.00','440.00']); original=deepcopy(d)
        rows=cell_source_catalog(d)
        self.assertEqual([r['cell_id'] for r in rows],['0','1'])
        self.assertTrue(all(r['source_sha256']==d['source_sha256'] and r['text']=='440.00' for r in rows))
        self.assertTrue(all('char_details' not in r and 'coordinates' not in r for r in rows))
        self.assertEqual(d,original)

    def test_duplicate_cells_with_layout_spaces_keep_verified_page_without_a_box(self):
        d=self.document(['ABCD','ABCD'])
        refs=_bind_evidence_locations(d,[dict(doc_code='PI',page=1,text='AB CD')])
        self.assertEqual(refs[0]['citation_status'],'verified')
        self.assertEqual(refs[0]['page'],1)
        self.assertIsNone(refs[0]['bbox'])
