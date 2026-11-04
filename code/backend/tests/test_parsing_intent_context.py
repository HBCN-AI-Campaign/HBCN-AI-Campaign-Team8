"""Synthetic context/transport checks; no original documents or model calls."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.pipeline import ParsingPipeline, resolve_parse_fields
from app.parsing.records import merge_records, validate_record
from app.parsing.structured import extract_structures
from app.parsing.terms import extract_terms
from tests.test_parsing_terms import Model


def page(number, texts):
    return Page(number, 1000, 1000, f'synthetic-image-{number}'.encode(), [
        Block(f'p{number}b{i}', text, [.1, .1 + i * .03, .8, .12 + i * .03],
              .99, 'native') for i, text in enumerate(texts)], needs_ocr=False)


class IntentContextTests(unittest.TestCase):
    def test_middle_structure_page_sees_previous_header_and_next_continuation(self):
        pages = [page(1, ['Borrower:', '(7) Alpha']), page(2, ['Beta']),
                 page(3, ['Limited']), page(4, ['Lender:', 'Facility/Amount:', 'Loan A']),
                 page(5, ['Loan B']), page(6, ['USD 123']),
                 page(7, ['Finance Documents:'])]
        before = deepcopy(pages)
        model = Mock()
        model.extract_records.return_value = dict(records=[], complete=False)
        extract_structures(pages, model, ParserSettings(_env_file=None), lambda **kw: None)
        contexts = {(call.args[1]['key'], call.kwargs['focus_page']): call.args[0]
                    for call in model.extract_records.call_args_list}
        for key, focus, expected in [('borrowers', 2, [1, 2, 3]),
                                     ('facility_limits', 5, [4, 5, 6]),
                                     ('borrower_allocations', 5, [4, 5, 6])]:
            with self.subTest(key=key):
                self.assertEqual([p.number for p in contexts[key, focus]], expected)
                self.assertEqual([p.image for p in contexts[key, focus]],
                                 [pages[n - 1].image for n in expected])
        self.assertEqual(pages, before)

    def test_terms_keep_remote_title_without_spending_pages_on_other_clauses(self):
        pages = [page(1, ['SCHEDULE OF FACILITIES', 'Loan A', 'Purpose', 'Working capital.']),
                 page(2, ['Utilization', 'On request only.']),
                 page(3, ['Interest', 'Benchmark plus']),
                 page(4, ['the agreed margin.']),
                 page(5, ['GENERAL TERMS AND CONDITIONS FOR FACILITIES'])]
        model = Model(pages)
        field, attempts = extract_terms(pages, model,
            ParserSettings(_env_file=None, max_terms_calls=3), lambda **kw: None)
        interest = next((context for context, spec, focus in model.calls if focus == 3), [])
        self.assertEqual([p.number for p in interest], [1, 3, 4])
        self.assertEqual(field['status'], 'accepted')
        self.assertEqual(len(attempts), 3)
        value = next(r for r in field['value'] if r['clause_heading'] == 'Interest')
        self.assertEqual(value['clause_text'], 'Benchmark plus the agreed margin.')

    def test_ocr_empty_page_inside_clause_is_still_supplied_as_image(self):
        pages = [page(1, ['SCHEDULE OF FACILITIES', 'Loan A', 'Purpose', 'Working capital.']),
                 page(2, ['Interest', 'Benchmark plus']), page(3, []),
                 page(4, ['the agreed margin.', 'GENERAL TERMS AND CONDITIONS FOR FACILITIES'])]
        model = Model(pages)
        extract_terms(pages, model,
            ParserSettings(_env_file=None, max_vision_pages_per_call=4), lambda **kw: None)
        context = next(context for context, spec, focus in model.calls
                       if focus == 2 and spec.get('scope') != 'image_fallback')
        self.assertEqual([p.number for p in context], [1, 2, 3, 4])
        self.assertEqual(context[2].image, pages[2].image)

    def visual_requests(self, type_code, count=4, limit=3, truncate_above=None):
        pages = [page(n, []) for n in range(1, count + 1)]
        model = Mock()
        def extract(context, type_code, specs, *, visual):
            if visual and truncate_above and len(context) > truncate_above:
                raise ParseError('SEMANTIC_OUTPUT_TRUNCATED')
            return []
        model.extract.side_effect = extract
        cfg = ParserSettings(_env_file=None, result_cache_enabled=False,
            regional_retry_pages=0, visual_correction_fields=0,
            max_vision_pages_per_call=limit)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'synthetic.pdf'
            path.write_bytes(b'synthetic-document')
            with patch('app.parsing.pipeline.prepare', return_value=pages):
                ParsingPipeline(cfg, ocr=Mock(), semantic=model).parse_document(
                    path, path.name, type_code=type_code)
        return [[p.number for p in call.args[0]] for call in model.extract.call_args_list
                if call.kwargs['visual']]

    def test_commitment_continuation_at_batch_boundary_reaches_one_visual_request(self):
        contexts = self.visual_requests('DRAWDOWN_INSTRUCTION')
        self.assertTrue(any(3 in context and 4 in context for context in contexts), contexts)
        self.assertEqual(len(contexts), 2)

    def test_continuation_windows_cover_boundaries_and_respect_configured_limit(self):
        for limit in (1, 2, 3):
            with self.subTest(limit=limit):
                contexts = self.visual_requests('DRAWDOWN_INSTRUCTION', count=6, limit=limit)
                self.assertEqual({n for context in contexts for n in context}, set(range(1, 7)))
                self.assertTrue(all(len(context) <= limit for context in contexts))
                if limit > 1:
                    for n in range(1, 6):
                        self.assertTrue(any(n in c and n + 1 in c for c in contexts), contexts)
        self.assertEqual(self.visual_requests('PAYMENT_INSTRUCTION'), [[1, 2, 3], [4]])

    def test_truncated_visual_batch_keeps_continuation_when_two_pages_fit(self):
        contexts = self.visual_requests('DRAWDOWN_INSTRUCTION', truncate_above=2)
        completed = [c for c in contexts if len(c) <= 2]
        for n in range(1, 4):
            self.assertTrue(any(n in c and n + 1 in c for c in completed), contexts)

    def test_sdk_keeps_original_number_and_different_scope_amount_sources(self):
        pages = [page(5, ['(7) Alpha Ltd']), page(7, ['Loan A', 'USD 101']),
                 page(8, ['Loan A', 'USD 89', 'ALPHA', 'USD 5'])]
        borrower = validate_record(dict(name='Alpha Ltd', cell_sources={
            'name': dict(raw_value='Alpha Ltd', block_ids=['p5b0'])}), 'borrowers', pages)
        limits = []
        for number, amount in [(7, '101'), (8, '89')]:
            limits.append(validate_record(dict(facility_name='Loan A', amount=amount, currency='USD',
                cell_sources={key: dict(raw_value=raw, block_ids=[f'p{number}b{index}'])
                    for key, raw, index in [('facility_name', 'Loan A', 0),
                                            ('amount', amount, 1), ('currency', 'USD', 1)]}),
                'facility_limits', pages))
        allocation = validate_record(dict(facility_name='Loan A', borrower_name='ALPHA',
            amount='5', currency='USD', cell_sources={
                key: dict(raw_value=raw, block_ids=[f'p8b{index}'])
                for key, raw, index in [('facility_name', 'Loan A', 0), ('borrower_name', 'ALPHA', 2),
                                        ('amount', '5', 3), ('currency', 'USD', 3)]}),
            'borrower_allocations', pages)
        fields = [dict(key=key, value=None, status='needs_review', data_type='rows',
                       row_results=rows, candidates=[], issues=[])
                  for key, rows in [('borrowers', [borrower]),
                                    ('facility_limits', merge_records('facility_limits', limits)),
                                    ('borrower_allocations', [allocation])]]
        result = dict(documents=[dict(doc_code='FOL-01', type_code='FACILITY_LETTER',
            source_sha256='a' * 64, fields=fields)])
        requests = []
        def runner(operation, payload):
            requests.append(deepcopy(payload))
            return dict(items=[], model_trace=[])
        resolve_parse_fields(result, runner=runner)
        sent = {f['key']: f for f in requests[0]['documents'][0]['fields']}
        self.assertEqual(sent['borrowers']['row_results'][0]['cells']['name']['sources'][0]['text'],
                         '(7) Alpha Ltd')
        rows = sent['facility_limits']['row_results']
        self.assertEqual([r['value']['amount'] for r in rows], ['101', '89'])
        self.assertEqual([r['cells']['amount']['sources'][0]['page'] for r in rows], [7, 8])
        self.assertTrue(all('CONFLICTING_ROW_VALUES' in r['issues'] for r in rows))
        self.assertEqual(sent['borrower_allocations']['row_results'][0]['value']['amount'], '5')
        self.assertEqual(result['documents'][0]['fields'], fields)


if __name__ == '__main__':
    unittest.main()
