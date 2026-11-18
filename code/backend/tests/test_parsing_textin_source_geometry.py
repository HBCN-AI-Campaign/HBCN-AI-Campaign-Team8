"""Offline source identity regressions; optional real receipt is kept outside Git."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.parsing.cache import ResultCache
from app.parsing.config import ParserSettings
from app.parsing.contracts import Page
from app.parsing.original_text_context import original_text_context
from app.parsing.pipeline import (_bind_evidence_locations, _set_field_evidence_locations,
                                  validate_candidate, ParsingPipeline)
from app.parsing.providers import TextInSdkProvider
from app.parsing.regional import remap_blocks
from app.parsing.source_geometry import (block_source, locate_quote, page_sources,
                                         without_character_geometry)
from app.business_review.c1 import _annotate_evidence_refs


def cell(identity='cell-a', text='AB', left=.2):
    return {'cell_id': identity, 'text': text,
            'coordinates': [left,.3,left+.2,.3,left+.2,.4,left,.4],
            'char_details': [
                {'index': 0, 'text': text[0], 'coordinates': [left,.31,left+.04,.31,left+.04,.36,left,.36]},
                {'index': 1, 'text': text[1], 'coordinates': [left+.06,.31,left+.1,.31,left+.1,.36,left+.06,.36]}]}


def element(cells=None):
    return {'element_id': 'element-a', 'text': '<table><tr><td>AB</td></tr></table>',
            'page_number': 1, 'coordinates': [.01,.01,.99,.01,.99,.99,.01,.99],
            'table_structure': {'cells': cells if cells is not None else [cell()]}}


class SourceGeometryTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.create_connection', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('T02_OFFLINE_ONLY'))
            guard.start(); self.addCleanup(guard.stop)
        self.provider = TextInSdkProvider(ParserSettings(_env_file=None), client=object())

    def sources(self, cells=None):
        self.page = Page(1,100,100,b'not-uploaded')
        blocks = self.provider.normalize_response({'elements': [element(cells)]}, [self.page])[1]
        return [block_source(block,1) for block in blocks]

    def document(self, sources, sha='a'*64):
        pages = [{'page': 1, 'text': sources[0]['text'], 'blocks': sources, 'method': 'stored_ocr'}]
        return {'doc_code': 'PI', 'doc_id': 7, 'pdf_file': '/original.pdf', 'page_count': 1,
                'source_sha256': sha, 'fields': [], 'machine_fields': {},
                'ocr_text_pages': pages, 'source_context': original_text_context(sha,pages,1)}

    def test_preserves_outer_text_and_real_cell_and_character_polygons(self):
        sources = self.sources()
        self.assertEqual(sources[0]['text'], element()['text'])
        self.assertEqual(sources[0]['source_geometry']['cells'][0], cell())
        location = locate_quote(sources,'AB',1)
        self.assertEqual(location['cell_id'],'cell-a')
        self.assertEqual(location['text_range'],[0,2])
        self.assertEqual(location['precision'],'character')
        self.assertAlmostEqual(location['bbox'][0],.2)
        self.assertAlmostEqual(location['bbox'][2],.3)

    def test_repeated_cells_need_specific_cell_id_not_first_match(self):
        sources = self.sources([cell(),cell('cell-b',left=.6)])
        self.assertIsNone(locate_quote(sources,'AB',1))
        found = locate_quote(sources,'AB',1,{'cell_id':'cell-b'})
        self.assertEqual(found['cell_id'],'cell-b')
        self.assertAlmostEqual(found['bbox'][0],.6)
        self.assertIsNone(locate_quote(sources,'AB',1,{'cell_id':'missing'}))

    def test_repeated_occurrence_in_one_cell_needs_character_range(self):
        repeated = cell(text='AB AB'); repeated.pop('char_details')
        sources = self.sources([repeated])
        self.assertIsNone(locate_quote(sources,'AB',1,{'cell_id':'cell-a'}))
        self.assertEqual(locate_quote(sources,'AB',1,{'cell_id':'cell-a','text_range':[3,5]})['precision'],'cell')

    def test_unlocated_duplicate_still_prevents_first_match(self):
        missing=cell('cell-b',left=.6);missing.pop('coordinates');missing.pop('char_details')
        sources=self.sources([cell(),missing])
        self.assertIsNone(locate_quote(sources,'AB',1))
        self.assertEqual(locate_quote(sources,'AB',1,{'cell_id':'cell-a'})['cell_id'],'cell-a')

    def test_missing_or_conflicting_characters_use_real_cell_box(self):
        for details in ([], [cell()['char_details'][0]], cell()['char_details']*2):
            source = cell();source['char_details']=details
            location = locate_quote(self.sources([source]),'AB',1)
            self.assertEqual(location['precision'],'cell')
            self.assertEqual(location['bbox'],[.2,.3,.4,.4])

    def test_bad_polygon_and_wrong_char_text_never_create_character_box(self):
        source=cell();source['char_details'][0]['text']='Z'
        self.assertEqual(locate_quote(self.sources([source]),'AB',1)['precision'],'cell')
        source['coordinates']=[-1]*8;source['char_details']=[]
        self.assertIsNone(locate_quote(self.sources([source]),'AB',1))

    def test_wrong_page_element_block_or_visual_transcription_never_gets_box(self):
        sources=self.sources()
        for selector in ({'element_id':'other'},{'block_id':'other'}):
            self.assertIsNone(locate_quote(sources,'AB',1,selector))
        self.assertIsNone(locate_quote(sources,'AB',2))
        sources[0]['text_origin']='model_transcription'
        self.assertIsNone(locate_quote(sources,'AB',1))

    def test_cache_and_receipt_roundtrip_preserve_geometry_without_network(self):
        original=self.document(self.sources())
        with tempfile.TemporaryDirectory() as folder:
            cache=ResultCache(root_dir=folder)
            cache.store('a'*64,'textin','vision','test',original)
            loaded=cache.reused(cache.load('a'*64,'textin','vision','test'),'original.pdf','/copied.pdf')
        self.assertEqual(loaded['ocr_text_pages'],original['ocr_text_pages'])
        self.assertEqual(page_sources(loaded['source_context']['pages']),original['ocr_text_pages'][0]['blocks'])

    def test_field_and_review_receive_same_real_location_without_changing_value(self):
        document=self.document(self.sources())
        ref={'doc_code':'PI','page':1,'text':'AB','bbox':[0,0,1,1]}
        field={'value':'human-or-vision-value','source':None}
        refs=_bind_evidence_locations(document,[ref])
        _set_field_evidence_locations(field,refs,document)
        self.assertEqual(field['value'],'human-or-vision-value')
        self.assertEqual(field['source']['cell_id'],'cell-a')
        annotated=_annotate_evidence_refs([ref],[document])[0]
        self.assertEqual(annotated['source']['text_range'],[0,2])
        self.assertEqual(annotated['bbox'],refs[0]['bbox'])
        self.assertEqual(ref['bbox'],[0,0,1,1])

    def test_changed_quote_or_wrong_sha_cannot_inherit_original_box(self):
        document=self.document(self.sources())
        for extra in ({'text':'ZZ'},{'text':'AB','source_sha256':'b'*64},
                      {'text':'AB','source':{'cell_id':'other'}}):
            ref={'doc_code':'PI','page':1,'bbox':[.01,.01,.99,.99],**extra}
            self.assertIsNone(_bind_evidence_locations(document,[ref])[0].get('bbox'))
            self.assertIsNone(_annotate_evidence_refs([ref],[document])[0].get('bbox'))

    def test_unlocated_update_drops_stale_geometry_and_rebind_keeps_original_selector(self):
        document=self.document(self.sources([cell(),cell('cell-b',left=.6)]))
        refs=_bind_evidence_locations(document,[{'doc_code':'PI','page':1,'text':'AB','cell_id':'cell-b'}])
        self.assertEqual(_bind_evidence_locations(document,refs,reuse=True)[0]['cell_id'],'cell-b')
        field={'value':'ZZ','source':deepcopy(refs[0])}
        _set_field_evidence_locations(field,[{'text':'ZZ','bbox':None}],document)
        self.assertEqual(field['value'],'ZZ')
        self.assertNotIn('cell_id',field['source'] or {})

    def test_review_repeated_text_with_cell_selector_and_without_selector(self):
        document=self.document(self.sources([cell(),cell('cell-b',left=.6)]))
        ref={'doc_code':'PI','page':1,'text':'AB'}
        self.assertIsNone(_annotate_evidence_refs([ref],[document])[0].get('bbox'))
        ref['cell_id']='cell-b'
        row=_annotate_evidence_refs([ref],[document])[0]
        self.assertEqual(row['source']['cell_id'],'cell-b')

    def test_candidate_ambiguous_cell_uses_page_not_outer_table_for_location(self):
        self.sources([cell(),cell('cell-b',left=.6)])
        self.page.blocks=self.provider.normalize_response({'elements':[element([cell(),cell('cell-b',left=.6)])]},[self.page])[1]
        spec={'key':'example','label':'Example','data_type':'text','visual':False}
        candidate=validate_candidate({'key':'example','raw_value':'AB','value':'AB',
                                      'block_ids':[self.page.blocks[0].id]},spec,[self.page],'ocr')
        self.assertIsNone(candidate['source']['bbox'])
        self.assertEqual(candidate['source']['page'],1)
        self.assertEqual(candidate['evidence'][0]['bbox'],[.01,.01,.99,.99])

    def test_regional_only_source_survives_cache_and_binds_field_and_review(self):
        initial=self.sources()[0]
        regional_element=element([cell('regional-cell','XY')]);regional_element['text']='XY'
        regional=self.provider.normalize_response({'elements':[regional_element]},[self.page])[1]
        regional=remap_blocks(regional,Page(1,100,100,b''),(10,20,60,70),1)
        sources=[initial,block_source(regional[0],1)]
        document=self.document(sources)
        with tempfile.TemporaryDirectory() as folder:
            cache=ResultCache(root_dir=folder);cache.store('a'*64,'textin','vision','test',document)
            restored=cache.load('a'*64,'textin','vision','test')['document']
        ref={'doc_code':'PI','page':1,'text':'XY'}
        self.assertEqual(_bind_evidence_locations(restored,[ref])[0]['cell_id'],'regional-cell')
        self.assertEqual(_annotate_evidence_refs([ref],[restored])[0]['cell_id'],'regional-cell')
        self.assertEqual(restored['ocr_text_pages'][0]['text'],initial['text'])

    def test_actual_parse_snapshot_keeps_late_regional_blocks_and_initial_page_text(self):
        initial=self.sources()[0]
        self.page.blocks=self.provider.normalize_response({'elements':[element()]},[self.page])[1]
        region=element([cell('regional-cell','XY')]);region['text']='XY'
        regional=self.provider.normalize_response({'elements':[region]},[self.page])[1]
        regional=remap_blocks(regional,self.page,(10,20,60,70),1)
        pipeline=ParsingPipeline(ParserSettings(_env_file=None,result_cache_enabled=False),
            ocr=SimpleNamespace(analyze=lambda page:page.blocks),
            semantic=SimpleNamespace(extract=lambda *args,**kwargs:[]))
        def add_region(pages,*args):
            pages[0].blocks.extend(regional)
            return []
        with tempfile.TemporaryDirectory() as folder:
            original=Path(folder)/'source.pdf';original.write_bytes(b'isolated test source')
            with patch('app.parsing.pipeline.prepare',return_value=[self.page]), \
                 patch.object(pipeline,'_retry_regions',side_effect=add_region), \
                 patch.object(pipeline,'_correct_from_pixels',return_value=[]):
                document=pipeline.parse_document(original,'source.pdf',type_code='PAYMENT_INSTRUCTION')
        self.assertEqual(document['ocr_text_pages'][0]['text'],initial['text'])
        self.assertEqual(locate_quote(page_sources(document['ocr_text_pages']),'XY',1)['cell_id'],'regional-cell')

    def test_conflicting_parent_page_or_block_identity_cannot_supply_fine_box(self):
        for level in ('page','block'):
            for key,bad in (('source_sha256','b'*64),('doc_id',8),('doc_code','other'),('pdf_file','/other.pdf')):
                document=self.document(self.sources())
                page=document['source_context']['pages'][0]
                target=page if level=='page' else page['blocks'][0]
                target[key]=bad
                ref={'doc_code':'PI','page':1,'text':'AB'}
                self.assertIsNone(_annotate_evidence_refs([ref],[document])[0].get('bbox'))

    def test_crop_geometry_maps_to_original_page_without_losing_source_ids(self):
        source=self.sources()[0]
        block=self.provider.normalize_response({'elements':[element()]},[self.page])[1][0]
        mapped=remap_blocks([block],Page(1,100,100,b''),(10,20,60,70),1)[0]
        found=locate_quote([block_source(mapped,1)],'AB',1)
        self.assertEqual(found['element_id'],'element-a')
        self.assertAlmostEqual(found['bbox'][0],.2)
        self.assertAlmostEqual(found['bbox'][1],.355)
        self.assertEqual(source['source_geometry']['cells'][0],cell())

    def test_legacy_geometry_is_optional_and_character_payload_stays_server_side(self):
        document=self.document(self.sources())
        wire=without_character_geometry(document)
        self.assertNotIn('char_details',json.dumps(wire))
        self.assertNotIn('source_geometry',json.dumps(wire))
        self.assertNotIn('blocks',wire['ocr_text_pages'][0])
        self.assertIn('char_details',json.dumps(document))
        self.assertEqual(wire['ocr_text_pages'][0]['text'],document['ocr_text_pages'][0]['text'])
        document['ocr_text_pages'][0]['blocks'][0].pop('source_geometry')
        self.assertIsNone(locate_quote(page_sources(document['ocr_text_pages']),'AB',1))

    @unittest.skipUnless(os.environ.get('T02_TEXTIN_RESPONSE'),'private real receipt not requested')
    def test_real_saved_payment_receipt_zero_ocr(self):
        raw=Path(os.environ['T02_TEXTIN_RESPONSE'])
        original=Path(os.environ['T02_ORIGINAL_PDF'])
        sha=hashlib.sha256(original.read_bytes()).hexdigest()
        summary=json.loads(raw.with_name('summary.private.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(sha,summary['source_sha256'])
        response=json.loads(raw.read_text(encoding='utf-8-sig'))
        blocks=self.provider.normalize_response(response,[Page(1,1191,1684,b'not-uploaded')])[1]
        sources=[block_source(block,1) for block in blocks]
        source=response['elements'][11]['table_structure']['cells'][55]
        quote=source['text'][24:32]
        location=locate_quote(sources,quote,1)
        self.assertEqual(location['cell_id'],source['cell_id'])
        self.assertEqual(location['text_range'],[24,32])
        self.assertEqual(location['precision'],'character')
        coords=[char['coordinates'] for char in source['char_details'][24:32]]
        expected=[min(x for c in coords for x in c[::2]),min(y for c in coords for y in c[1::2]),
                  max(x for c in coords for x in c[::2]),max(y for c in coords for y in c[1::2])]
        self.assertEqual(location['bbox'],expected)
        document=self.document(sources,sha)
        ref={'doc_code':'PI','page':1,'text':quote}
        field=_bind_evidence_locations(document,[ref])[0]
        reviewed=_annotate_evidence_refs([ref],[document])[0]
        self.assertEqual(field['bbox'],expected)
        self.assertEqual(reviewed['bbox'],expected)
        self.assertEqual(reviewed['source']['source_sha256'],sha)


if __name__=='__main__':
    unittest.main()
