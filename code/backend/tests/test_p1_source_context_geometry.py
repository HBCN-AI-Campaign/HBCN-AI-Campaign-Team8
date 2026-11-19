"""Equal-page context unions retain literal provenance without picking a box."""
from copy import deepcopy
from unittest import TestCase

from app.parsing.original_text_context import original_text_context
from app.parsing.source_geometry import locate_quote, page_sources
from tests.test_parsing_textin_source_geometry import element, cell


class ContextGeometryTests(TestCase):
    def page(self, left=.2):
        return dict(page=1, text='AB', method='stored_ocr', blocks=[dict(
            page=1, text='AB', method='textin_sdk', block_id='b',
            source_geometry=dict(version='textin-geometry/1', element_id='e',
                                 cells=[cell(left=left)]))])

    def test_equal_text_richer_second_page_preserves_anchor_in_both_orders(self):
        rich=self.page(); plain={**rich,'blocks':[]}; before=deepcopy([plain,rich])
        for pages in ([plain,rich],[rich,plain],[plain,rich,rich]):
            result=original_text_context('a'*64,pages,1)
            location=locate_quote(page_sources(result['pages']),'AB',1)
            self.assertEqual(location['cell_id'],'cell-a')
            self.assertEqual(location['text_range'],[0,2])
            self.assertEqual(len(result['pages'][0]['blocks']),1)
        self.assertEqual([plain,rich],before)

    def test_equal_page_text_conflicting_geometry_cannot_select_last_copy(self):
        context=original_text_context('a'*64,[self.page(.2),self.page(.6)],1)
        self.assertEqual(len(context['pages'][0]['blocks']),2)
        self.assertIsNone(locate_quote(page_sources(context['pages']),'AB',1))

    def test_different_page_text_still_remains_a_source_conflict(self):
        context=original_text_context('a'*64,[self.page(),{**self.page(),'text':'OTHER'}],1)
        self.assertEqual(context['pages'],[])
        self.assertEqual(context['conflicting_pages'],[1])

    def test_non_amount_literal_anchors_survive_context_field_and_review(self):
        from app.parsing.pipeline import _bind_evidence_locations, _set_field_evidence_locations
        from app.business_review.c1 import _annotate_evidence_refs
        from app.parsing.providers import TextInSdkProvider
        from app.parsing.config import ParserSettings
        from app.parsing.contracts import Page
        from app.parsing.source_geometry import block_source
        for key, text in [('account', 'ACCT-017602'), ('date', '2026-11-19'),
                          ('name', 'Global Service Ltd.'), ('clause', 'Pay within\n30 days')]:
            with self.subTest(key=key):
                literal = cell(identity=key, text=text)
                literal['char_details'] = [dict(index=i, text=char,
                    coordinates=[.1+i*.01,.3,.108+i*.01,.3,.108+i*.01,.35,.1+i*.01,.35])
                    for i,char in enumerate(text)]
                raw=element([literal]); raw['text']=text
                provider=TextInSdkProvider(ParserSettings(_env_file=None),client=object())
                sources=[block_source(b,1) for b in provider.normalize_response(
                    {'elements':[raw]},[Page(1,100,100,b'')])[1]]
                page=dict(page=1,text=text,blocks=sources,method='stored_ocr')
                context=original_text_context('a'*64,[{**page,'blocks':[]},page],1)
                doc=dict(doc_code='PI',doc_id=7,source_sha256='a'*64,page_count=1,
                    pdf_file='/original.pdf',fields=[],ocr_text_pages=context['pages'],source_context=context)
                ref=dict(doc_code='PI',page=1,text=text,cell_id=key)
                refs=_bind_evidence_locations(doc,[ref])
                field=dict(value='normalized display')
                _set_field_evidence_locations(field,refs,doc)
                reviewed=_annotate_evidence_refs([ref],[doc])[0]
                self.assertEqual(field['value'],'normalized display')
                self.assertEqual(field['source']['cell_id'],key)
                self.assertEqual(field['source']['text_range'],[0,len(text)])
                self.assertEqual(reviewed['source']['bbox'],field['source']['bbox'])
                self.assertEqual(reviewed['source']['cell_id'],key)
