"""Source-boundary planning; no OCR, model, DB or private fixture required."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from app.parsing.contracts import Block, Page
from app.parsing.semantic_chunks import semantic_chunks


def page(number,texts):
    return Page(number,1000,1000,b'original image',[
        Block(f'p{number}b{index}',text,[.1,.1+index*.03,.8,.12+index*.03],.99,'textin_sdk')
        for index,text in enumerate(texts)])


class SemanticChunksTests(unittest.TestCase):
    def plan(self,pages):
        return semantic_chunks(pages,ordinary_page_limit=3,semantic_page_limit=6)

    def test_complete_borrower_limit_and_cross_page_schedule_keep_original_source(self):
        pages=[page(1,['ordinary cover']),page(2,['Borrower:','First entity']),
               page(3,['Second entity','Lender: Bank','Facility/Amount:','First table rows']),
               page(4,['Continuation table rows','Security:']),
               page(5,['SCHEDULE OF FACILITIES','Revolving Facility','Default Interest','Foreign currency overdue:']),
               page(6,['3% plus applicable rate.','GENERAL TERMS AND CONDITIONS FOR FACILITIES']),
               page(7,['Independent source page'])]
        before=deepcopy(pages)
        chunks,receipt=self.plan(pages)
        self.assertEqual([[1],[2,3],[3,4],[5,6],[7]],[[p.number for p in c.pages] for c in chunks])
        self.assertEqual([],receipt['missing_pages'])
        self.assertEqual({'3':[1,2]},receipt['duplicate_context_pages'])
        self.assertTrue(all(c.context_complete for c in chunks))
        self.assertEqual(pages,before)
        self.assertTrue(all(p is next(original for original in pages if original.number==p.number) for c in chunks for p in c.pages))

    def test_section_locator_failure_does_not_block_other_section_or_ordinary_pages(self):
        pages=[page(i,['original']) for i in range(1,8)]
        def locate(all_pages,key):
            if key=='borrowers':raise RuntimeError('isolated locator failure')
            return [(p,p.blocks[0]) for p in all_pages[2:5]],None
        with patch('app.parsing.semantic_chunks.section_scope',side_effect=locate),patch('app.parsing.semantic_chunks.clause_scopes',return_value=([],[],[])):
            chunks,receipt=self.plan(pages)
        self.assertEqual([[1,2],[3,4,5],[6,7]],[[p.number for p in c.pages] for c in chunks])
        self.assertEqual('section',chunks[1].kind)
        self.assertEqual([],receipt['missing_pages'])
        self.assertEqual('SEMANTIC_SECTION_PLANNING_FAILED',receipt['scope_issues'][0]['code'])

    def test_oversize_scope_preserves_adjacent_original_page_and_reports_context_split(self):
        pages=[page(i,['original']) for i in range(1,14)]
        def locate(all_pages,key):
            return ([(p,p.blocks[0]) for p in all_pages],None) if key=='borrowers' else ([], 'NOT_FOUND')
        with patch('app.parsing.semantic_chunks.section_scope',side_effect=locate),patch('app.parsing.semantic_chunks.clause_scopes',side_effect=RuntimeError('isolated')):
            chunks,receipt=self.plan(pages)
        self.assertEqual([[1,2,3,4,5,6],[6,7,8,9,10,11],[11,12,13]],[[p.number for p in c.pages] for c in chunks])
        self.assertTrue(all(not c.context_complete for c in chunks))
        self.assertTrue(all('SEMANTIC_SCOPE_SPLIT_CONTEXT_INCOMPLETE' in c.issues for c in chunks))
        self.assertEqual([],receipt['missing_pages'])

    def test_unknown_scopes_cover_every_source_without_bridging_nonadjacent_pages(self):
        pages=[page(i,['original']) for i in (1,2,8,9,10,11)]
        chunks,receipt=self.plan(pages)
        self.assertEqual([[1,2],[8,9,10],[11]],[[p.number for p in c.pages] for c in chunks])
        self.assertEqual([],receipt['missing_pages'])
        self.assertTrue(receipt['scope_issues'])

    def test_empty_ocr_page_inside_known_section_keeps_its_image_context(self):
        pages=[page(1,['Borrower:','First entity']),page(2,[]),page(3,['Second entity','Lender: Bank'])]
        chunks,receipt=self.plan(pages)
        self.assertEqual([[1,2,3]],[[p.number for p in c.pages] for c in chunks])
        self.assertIs(chunks[0].pages[1],pages[1])
        self.assertEqual(b'original image',chunks[0].pages[1].image)
        self.assertEqual([],receipt['missing_pages'])


if __name__=='__main__':unittest.main()
