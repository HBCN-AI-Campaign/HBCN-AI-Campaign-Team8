"""Offline regression for FOL image entry points, scopes and bounded coverage."""
from copy import deepcopy
from hashlib import sha256
import socket
import unittest
from unittest.mock import patch

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.structured import extract_structures
from app.parsing.terms import extract_terms
from tests.test_parsing_terms import sample, Model


def pages(count=2):
    return [Page(n,100,100,f'actual-page-{n}'.encode(),[]) for n in range(1,count+1)]


def visual_row(key, page=1):
    values={
        'borrowers':dict(name='Alpha Ltd'),
        'facility_limits':dict(facility_name='Loan A',amount='9007199254740993.01',currency='USD'),
        'borrower_allocations':dict(facility_name='Loan A',borrower_name='Alpha Ltd',amount='100',currency='USD'),
        'facility_terms':dict(facility_name='Loan A',clause_heading='Purpose',
                              clause_text='Working capital only if agreed by the Lender.'),
    }[key]
    return {**values,'cell_sources':{k:dict(raw_value=v,page=page,block_ids=[]) for k,v in values.items()}}


class Visual:
    def __init__(self, callback=None):
        self.calls=[];self.callback=callback

    def extract_records(self, context, spec, *, focus_page):
        self.calls.append((context,deepcopy(spec),focus_page))
        if self.callback:return self.callback(context,spec,focus_page)
        return dict(records=[visual_row(spec['key'],focus_page)],complete=True)


class FacilityImageFallbackTests(unittest.TestCase):
    def setUp(self):
        self.network=patch.object(socket.socket,'connect',side_effect=AssertionError('OFFLINE_NETWORK_BLOCKED'))
        self.network.start();self.addCleanup(self.network.stop)

    def cfg(self, **kw):
        return ParserSettings(_env_file=None,**kw)

    def test_empty_ocr_all_structure_fields_call_images_and_keep_real_evidence(self):
        inputs=pages(1);model=Visual()
        fields,attempts=extract_structures(inputs,model,self.cfg(),lambda **kw:None)
        self.assertEqual([a['key'] for a in attempts],['borrowers','facility_limits','borrower_allocations'])
        for field in fields:
            self.assertIsNone(field['source']);self.assertIsNone(field['value'])
            self.assertEqual(field['unvisited_pages'],[])
            row=field['row_results'][0]
            self.assertEqual(row['status'],'needs_review')
            self.assertIn('STRUCTURE_SCOPE_UNVERIFIED',row['issues'])
            self.assertIsNotNone(row['value'])
            for cell in row['cells'].values():
                source=cell['sources'][0]
                self.assertEqual(source['page'],1)
                self.assertEqual(source['image_sha256'],sha256(inputs[0].image).hexdigest())
                self.assertIsNone(source['bbox']);self.assertIsNone(source['block_id'])
        self.assertEqual(fields[1]['row_results'][0]['value']['amount'],'9007199254740993.01')

    def test_missing_end_does_not_skip_structure_and_context_includes_neighbours(self):
        inputs=pages(3)
        inputs[0].blocks=[Block('borrower-heading','Borrower:',None,.99,'textin_sdk')]
        model=Visual()
        fields,attempts=extract_structures(inputs,model,self.cfg(max_structure_calls=9),lambda **kw:None)
        self.assertIn('STRUCTURE_SECTION_END_NOT_FOUND',fields[0]['issues'])
        middle=[c for c in model.calls if c[1]['key']=='borrowers' and c[2]==2][0]
        self.assertEqual([p.number for p in middle[0]],[1,2,3])
        self.assertTrue(middle[1]['visual_fallback'])
        self.assertEqual(len(attempts),9)

    def test_structure_budget_is_shared_without_starving_independent_fields(self):
        model=Visual()
        fields,attempts=extract_structures(pages(5),model,self.cfg(max_structure_calls=3),lambda **kw:None)
        self.assertEqual({a['key'] for a in attempts},{'borrowers','facility_limits','borrower_allocations'})
        for field in fields:
            self.assertEqual(field['unvisited_pages'],[2,3,4,5])
            self.assertIn('STRUCTURE_CALL_BUDGET_EXCEEDED',field['issues'])
            self.assertTrue(field['row_results'])

    def test_structure_image_failure_is_local_and_zero_budget_is_explicit(self):
        def fail(context,spec,focus):
            if spec['key']=='borrowers':raise ParseError('VISION_HTTP_503')
            return dict(records=[visual_row(spec['key'],focus)],complete=True)
        fields,attempts=extract_structures(pages(1),Visual(fail),self.cfg(),lambda **kw:None)
        self.assertIn('VISION_HTTP_503',fields[0]['issues'])
        self.assertTrue(fields[1]['row_results']);self.assertTrue(fields[2]['row_results'])
        fields,attempts=extract_structures(pages(1),Visual(),self.cfg(max_structure_calls=0),lambda **kw:None)
        self.assertEqual(attempts,[])
        self.assertTrue(all(f['unvisited_pages']==[1] for f in fields))

    def test_terms_without_ocr_schedule_still_read_images_and_keep_unverified_rows(self):
        model=Visual();inputs=pages(2)
        field,attempts=extract_terms(inputs,model,self.cfg(),lambda **kw:None)
        self.assertEqual([a['focus_page'] for a in attempts],[1,2])
        self.assertIn('TERMS_SCHEDULE_NOT_FOUND',field['issues'])
        self.assertIsNone(field['value']);self.assertIsNone(field['source'])
        self.assertTrue(field['row_results'])
        self.assertTrue(all(r['status']=='needs_review' for r in field['row_results']))
        self.assertTrue(all('TERMS_SCOPE_UNVERIFIED' in r['issues'] for r in field['row_results']))
        self.assertEqual(field['unvisited_pages'],[])
        self.assertTrue(all('expected_clauses' not in s for _,s,_ in model.calls))

    def test_terms_missing_end_and_context_only_rows_are_not_misattributed(self):
        inputs=pages(2)
        inputs[0].blocks=[Block('heading','SCHEDULE OF FACILITIES',None,.99,'textin_sdk')]
        def once(context,spec,focus):
            row=visual_row('facility_terms',1)
            row['cell_sources']['clause_text']['page']=2
            return dict(records=[row],complete=False)
        model=Visual(once)
        field,attempts=extract_terms(inputs,model,self.cfg(),lambda **kw:None)
        self.assertEqual(len(attempts),2)
        self.assertIn('TERMS_SCHEDULE_END_NOT_FOUND',field['issues'])
        self.assertIn('TERMS_PAGE_INCOMPLETE',field['issues'])
        self.assertEqual(len(field['row_results']),1)
        self.assertEqual(field['row_results'][0]['focus_page'],1)
        self.assertEqual(attempts[1]['ignored_context_rows'],1)
        self.assertEqual([p.number for p in model.calls[0][0]],[1,2])

    def test_terms_budget_and_page_limit_are_visible_without_disabling_images(self):
        model=Visual()
        field,attempts=extract_terms(pages(3),model,self.cfg(max_terms_calls=1,max_vision_pages_per_call=1),lambda **kw:None)
        self.assertEqual(len(attempts),1);self.assertEqual(len(model.calls[0][0]),1)
        self.assertIn('TERMS_CALL_BUDGET_EXCEEDED',field['issues'])
        self.assertEqual(field['unvisited_pages'],[2,3])
        self.assertTrue(field['row_results'])

    def test_structure_limit_keeps_focus_page_and_marks_missing_context(self):
        model=Visual()
        fields,attempts=extract_structures(pages(2),model,self.cfg(max_structure_calls=6,max_vision_pages_per_call=1),lambda **kw:None)
        self.assertTrue(all([p.number for p in context]==[focus] for context,_,focus in model.calls))
        self.assertTrue(all('STRUCTURE_CONTEXT_PAGE_LIMIT' in field['issues'] for field in fields))

    def test_known_structure_scope_keeps_ocr_empty_continuation_page(self):
        inputs=pages(3)
        inputs[0].blocks=[Block('start','Borrower:',None,.99,'textin_sdk'),
                          Block('name','Alpha Ltd',None,.99,'textin_sdk')]
        inputs[2].blocks=[Block('end','Lender:',None,.99,'textin_sdk')]
        model=Visual()
        fields,attempts=extract_structures(inputs,model,self.cfg(),lambda **kw:None)
        calls=[call for call in model.calls if call[1]['key']=='borrowers']
        self.assertEqual([focus for _,_,focus in calls],[1,2])
        self.assertIn(inputs[1].image,[p.image for context,_,_ in calls for p in context])
        self.assertNotIn('STRUCTURE_SECTION_END_NOT_FOUND',fields[0]['issues'])

    def test_scoped_model_incomplete_triggers_image_fallback_instead_of_stopping(self):
        inputs=sample();original=Model(inputs);calls=[]
        class Incomplete:
            def extract_records(self,context,spec,*,focus_page):
                calls.append((context,spec,focus_page))
                if spec.get('visual_fallback'):
                    return dict(records=[visual_row('facility_terms',focus_page)],complete=False)
                return dict(original.extract_records(context,spec,focus_page=focus_page),complete=False)
        field,attempts=extract_terms(inputs,Incomplete(),self.cfg(),lambda **kw:None)
        self.assertTrue(any(spec.get('visual_fallback') for _,spec,_ in calls))
        self.assertIn('TERMS_PAGE_INCOMPLETE',field['issues'])
        self.assertIsNone(field['value'])
        self.assertTrue(all(r['status']!='accepted' for r in field['row_results']))

    def test_terms_image_failure_does_not_skip_next_page(self):
        def fail(context,spec,focus):
            if focus==1:raise ParseError('VISION_HTTP_503')
            return dict(records=[visual_row('facility_terms',2)],complete=True)
        field,attempts=extract_terms(pages(2),Visual(fail),self.cfg(),lambda **kw:None)
        self.assertEqual([a['status'] for a in attempts],['failed','completed'])
        self.assertIn('VISION_HTTP_503',field['issues'])
        self.assertEqual(field['row_results'][0]['focus_page'],2)


if __name__=='__main__':unittest.main()
