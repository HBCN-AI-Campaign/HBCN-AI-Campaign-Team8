"""Offline checks for optional native geometry and image-only goods rows."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import unittest

from app.parsing.config import ParserSettings
from app.parsing.contracts import Page, ParseError
from app.parsing.invoice_items import extract_invoice_items
from app.parsing.pipeline import ParsingPipeline


def image_row(page=1, description='Printed goods'):
    values=dict(description=description,quantity='2',unit='PCS',unit_price='3.00',amount='6.00',currency='USD')
    return {**values,'cell_sources':{key:dict(page=page,raw_value=value,block_ids=[])
                                   for key,value in values.items()}}


def image_pages(count=1):
    return [Page(number,100,100,b'actual-page-'+str(number).encode(),[],needs_ocr=False)
            for number in range(1,count+1)]


class Images:
    def __init__(self,responses):self.responses=responses;self.calls=[];self.scalar_specs=[]
    def extract(self,pages,tcode,specs,*,visual):
        self.scalar_specs.append([s['key'] for s in specs])
        return []
    def extract_records(self,pages,spec,*,focus_page):
        self.calls.append(dict(page=focus_page,context=[p.number for p in pages],spec=deepcopy(spec)))
        response=self.responses.get(focus_page,dict(records=[],complete=True))
        if isinstance(response,Exception):raise response
        return deepcopy(response)


class GoodsImageFallbackTests(unittest.TestCase):
    def setUp(self):
        self.network=patch('socket.socket.connect',side_effect=AssertionError('OFFLINE_NETWORK_BLOCKED'))
        self.network.start();self.addCleanup(self.network.stop)

    def cfg(self,**kwargs):
        return ParserSettings(_env_file=None,regional_retry_pages=0,visual_correction_fields=0,**kwargs)

    def run_pipeline(self,pages,semantic,scope,type_code='COMMERCIAL_CONTRACT'):
        with patch('app.parsing.pipeline.prepare',return_value=pages), \
             patch('app.parsing.goods_tables.native_goods_scope',**scope), \
             patch.object(Path,'read_bytes',return_value=b'isolated-original'):
            return ParsingPipeline(self.cfg(),ocr=object(),semantic=semantic).parse_document(
                Path('isolated.pdf'),'isolated.pdf',type_code=type_code)

    def test_single_page_without_native_scope_still_extracts_unnumbered_image_row(self):
        for type_code in ('COMMERCIAL_CONTRACT','COMMERCIAL_ORDER'):
            with self.subTest(type_code=type_code):
                provider=Images({1:dict(records=[image_row()],complete=True)})
                scope=dict(status='not_detected',method='test',regions=[],rows=[],description_sources=[],issues=[])
                doc=self.run_pipeline(image_pages(),provider,dict(return_value=scope),type_code)
                field=next(f for f in doc['fields'] if f['key']=='line_items')
                self.assertEqual([call['page'] for call in provider.calls],[1])
                self.assertTrue(all('line_items' not in specs for specs in provider.scalar_specs))
                self.assertFalse(provider.calls[0]['spec']['numbered'])
                row=field['row_results'][0]
                self.assertNotIn('line_no',row['value'])
                self.assertEqual(row['value']['amount'],'6.00')
                self.assertEqual(row['cells']['amount']['sources'][0]['method'],'vision_image')
                self.assertIsNone(field['source'])
                self.assertEqual(row['status'],'needs_review')
                self.assertIn('NATIVE_TABLE_SCOPE_NOT_CONFIRMED',field['issues'])

    def test_native_scope_exception_does_not_abort_image_fallback(self):
        provider=Images({1:dict(records=[image_row()],complete=True)})
        doc=self.run_pipeline(image_pages(),provider,dict(side_effect=ValueError('native reader failed')))
        field=next(f for f in doc['fields'] if f['key']=='line_items')
        self.assertEqual(len(provider.calls),1)
        self.assertEqual(field['table_scope']['status'],'unavailable')
        self.assertIn('NATIVE_TABLE_SCOPE_UNAVAILABLE',field['issues'])
        self.assertTrue(field['row_results'])

    def test_neighbour_rows_are_excluded_but_continuation_context_is_available(self):
        provider=Images({1:dict(records=[image_row(1)],complete=True),
                         2:dict(records=[image_row(1),image_row(2,'Second goods')],complete=True),
                         3:dict(records=[],complete=True)})
        field,_=extract_invoice_items(image_pages(3),provider,self.cfg(),lambda **_:None,numbered=False)
        self.assertEqual([c['context'] for c in provider.calls],[[1,2],[1,2,3],[2,3]])
        self.assertEqual([r['focus_page'] for r in field['row_results']],[1,2])
        self.assertEqual([r['value']['description'] for r in field['row_results']],['Printed goods','Second goods'])

    def test_legitimate_identical_rows_are_not_collapsed_or_given_fake_numbers(self):
        provider=Images({1:dict(records=[image_row(),image_row()],complete=True),
                         2:dict(records=[image_row(2)],complete=True)})
        field,_=extract_invoice_items(image_pages(2),provider,self.cfg(),lambda **_:None,numbered=False)
        self.assertEqual(len(field['row_results']),3)
        self.assertTrue(all('line_no' not in r['value'] for r in field['row_results']))

    def test_context_and_call_budget_are_bounded_without_hiding_unread_pages(self):
        provider=Images({1:dict(records=[image_row()],complete=True)})
        field,attempts=extract_invoice_items(image_pages(3),provider,
            self.cfg(max_vision_pages_per_call=1,max_structure_calls=1),lambda **_:None,numbered=False)
        self.assertEqual(provider.calls[0]['context'],[1])
        self.assertEqual(field['unprocessed_pages'],[2,3])
        self.assertEqual(field['context_limited_pages'],[1])
        self.assertIn('STRUCTURE_CALL_BUDGET_EXCEEDED',field['issues'])
        self.assertIn('STRUCTURE_CONTEXT_PAGE_LIMIT',field['issues'])
        self.assertTrue(field['row_results'])
        self.assertEqual(len(attempts),1)

    def test_page_failure_keeps_other_page_rows_and_continues(self):
        provider=Images({1:ParseError('VISION_HTTP_503'),2:dict(records=[image_row(2)],complete=True)})
        field,attempts=extract_invoice_items(image_pages(2),provider,self.cfg(),lambda **_:None,numbered=False)
        self.assertEqual([a['status'] for a in attempts],['failed','completed'])
        self.assertIn('VISION_HTTP_503',field['issues'])
        self.assertEqual(field['row_results'][0]['focus_page'],2)


if __name__=='__main__':unittest.main()
