"""Offline bad-case regressions; synthetic receipts are not model acceptance."""
from copy import deepcopy
import unittest
from unittest.mock import Mock

from app.parsing.pipeline import ParsingPipeline, validate_candidate, _recover_value
from app.parsing.records import validate_record
from app.parsing.registry import FIELDS
from tests.test_parsing_records import page, row
from tests import test_parsing_region_payload as regional
from tests import test_parsing_semantic_ownership as semantic
from app.parsing.records import row_schema, ocr_quote_text
from app.parsing.terms import _validate, clause_scopes, literal_row
from app.parsing.term_facts import _proof
from tests import test_parsing_terms as terms


class BadCaseRegressions(unittest.TestCase):
    def test_html_cell_quote_uses_visible_text_and_retains_original_source(self):
        p = page(1, ['<table><tr><td>Alpha<br/>Ltd</td>'
                     '<td>USD&nbsp;1,000,000</td></tr></table>'])
        value = row(ids={key: 'p1b0' for key in ('facility_name', 'amount', 'currency')})
        before = deepcopy(p.blocks[0])
        result = validate_record(value, 'facility_limits', [p])
        self.assertNotIn('CELL_QUOTE_NOT_GROUNDED', result['issues'])
        self.assertEqual(result['value']['amount'], '1000000')
        self.assertEqual(result['cells']['facility_name']['raw_value'], 'Alpha Ltd')
        self.assertEqual(result['cells']['amount']['sources'][0]['text'], before.text)
        self.assertEqual(p.blocks[0], before)

    def test_context_retry_at_pixel_limit_still_sends_continuation_without_ocr(self):
        p = regional.page(7)
        before, after = regional.page(6), regional.page(8)
        spec = next(s for s in FIELDS['DRAWDOWN_INSTRUCTION'] if s['key'] == 'interest_rate')
        candidate = validate_candidate(dict(key=spec['key'], value=None, raw_value='unresolved options',
            block_ids=[], page=7, visual_state='ambiguous'), spec, [p], 'vision')
        model = Mock()
        model.extract.return_value = []
        ocr = Mock()
        ocr.analyze.side_effect = AssertionError('No repeated OCR')
        cfg = regional.RegionPayloadTests().config(max_pixels=p.width * p.height)
        attempts = ParsingPipeline(cfg, ocr=ocr, semantic=model)._retry_regions(
            [before, p, after], 'DRAWDOWN_INSTRUCTION', [spec], {spec['key']: [candidate]})
        self.assertEqual(len(attempts), 1)
        views = model.extract.call_args.args[0]
        self.assertEqual([view.number for view in views], [7, 6, 8])
        self.assertEqual(views[0].image, p.image)
        self.assertIsNot(views[0], p)
        ocr.analyze.assert_not_called()

    def test_sdk_receives_existing_four_row_schemas_and_definition_notes(self):
        keys = ('borrowers', 'facility_limits', 'borrower_allocations', 'facility_terms')
        payload, _ = semantic.SemanticOwnershipTests().resolved(
            'FACILITY_LETTER', dict(borrowers=[{'name': 'Alpha Ltd'}],
                facility_limits=[{'facility_name': 'Loan', 'amount': '10', 'currency': 'USD'}],
                borrower_allocations=[{'facility_name': 'Loan', 'borrower_name': 'Alpha Ltd',
                                      'amount': '10', 'currency': 'USD'}],
                facility_terms=[{'facility_name': 'Loan', 'clause_heading': 'Purpose',
                                 'clause_text': 'Working capital.'}]))
        definitions = {item['definition']['key']: item['definition'] for item in payload['items']}
        for key in keys:
            with self.subTest(key=key):
                self.assertEqual(definitions[key].get('row_schema'), row_schema(key))
                self.assertTrue(definitions[key].get('note'))

    def test_html_cells_do_not_join_separate_numbers_into_a_quote(self):
        p = page(1, ['<table><tr><td>Alpha Ltd</td><td>USD1,000</td><td>,000</td></tr></table>'])
        value = row(ids={key: 'p1b0' for key in ('facility_name', 'amount', 'currency')})
        result = validate_record(value, 'facility_limits', [p])
        self.assertIn('CELL_QUOTE_NOT_GROUNDED', result['cells']['amount']['issues'])

    def test_literal_angle_brackets_and_invented_quotes_are_not_removed(self):
        p = page(1, ['Alpha <Unknown> Ltd', 'USD1,000,000'])
        result = validate_record(row('Alpha Ltd'), 'facility_limits', [p])
        self.assertIn('CELL_QUOTE_NOT_GROUNDED', result['cells']['facility_name']['issues'])

    def test_date_recovery_never_chooses_first_of_multiple_dates(self):
        spec = next(s for s in FIELDS['DRAWDOWN_INSTRUCTION'] if s['key'] == 'maturity_date')
        raw = '签署2026-10-12；到期2026-11-11'
        self.assertIsNone(_recover_value(raw, spec))
        self.assertIsNone(_recover_value('签署2026-10-12；到期12/11/2026', spec))
        self.assertIsNone(_recover_value('Signed 2026-10-12; expires 11 November 2026', spec))
        self.assertEqual(_recover_value('到期2026-11-11', spec), '2026-11-11')
        self.assertEqual(_recover_value('Expires 11 November 2026', spec), '2026-11-11')
        p = page(1, [raw])
        result = validate_candidate(dict(key=spec['key'], value=None, raw_value=raw,
            block_ids=['p1b0'], visual_state='clear'), spec, [p], 'ocr_semantic')
        self.assertIsNone(result['normalized_value'])
        self.assertEqual(result['raw_value'], raw)
        self.assertEqual(result['evidence'][0]['text'], raw)

    def test_html_clause_completeness_uses_same_visible_text_without_omitting_conditions(self):
        pages = terms.sample()
        pages[0].blocks[3].text = '<td>Working capital,<br>including repayment only if agreed by the Lender.</td>'
        clause = clause_scopes(pages)[0][0]
        value = literal_row(clause)
        visible = 'Working capital, including repayment only if agreed by the Lender.'
        value['clause_text'] = visible
        value['cell_sources']['clause_text']['raw_value'] = visible
        result = _validate(value, clause, pages)
        self.assertEqual(result['status'], 'accepted')
        self.assertTrue(_proof(result))
        value['clause_text'] = 'Working capital'
        value['cell_sources']['clause_text']['raw_value'] = 'Working capital'
        self.assertIn('TERMS_CLAUSE_NOT_COMPLETE', _validate(value, clause, pages)['issues'])
        self.assertEqual(ocr_quote_text('Alpha&notBorrower'), 'Alpha&notBorrower')

    def test_context_retry_respects_page_budget_without_repeating_identical_request(self):
        p = regional.page(7)
        spec = next(s for s in FIELDS['DRAWDOWN_INSTRUCTION'] if s['key'] == 'interest_rate')
        candidate = validate_candidate(dict(key=spec['key'], value=None, raw_value='unresolved options',
            block_ids=[], page=7, visual_state='ambiguous'), spec, [p], 'vision')
        for limit in (1, 2):
            with self.subTest(limit=limit):
                model, ocr = Mock(), Mock()
                model.extract.return_value = []
                cfg = regional.RegionPayloadTests().config(max_pixels=p.width * p.height,
                                                          max_vision_pages_per_call=limit)
                ParsingPipeline(cfg, ocr=ocr, semantic=model)._retry_regions(
                    [regional.page(6), p, regional.page(8)], 'DRAWDOWN_INSTRUCTION', [spec],
                    {spec['key']: [candidate]})
                if limit == 1:
                    model.extract.assert_not_called()
                else:
                    self.assertEqual([view.number for view in model.extract.call_args.args[0]], [7, 8])
                ocr.analyze.assert_not_called()


if __name__ == '__main__':
    unittest.main()
