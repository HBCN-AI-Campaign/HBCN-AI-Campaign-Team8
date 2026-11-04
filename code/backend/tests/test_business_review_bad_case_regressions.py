"""Synthetic offline reproductions; no API, DB, OCR or paid model calls."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client, Question, decide, _evidence_refs_supported
from app.business_review.c1_rule_review import review_rules
from app.rule_engine.base import DocBundle, Status
from app.rule_engine.rules_v2 import R09S03_InterestPeriodInFOLOptions, R10S02_InterestRateMatchesFOL
from app.rule_engine.rules import R_DrawdownAmountWithinFacility


class BusinessBadCaseRegressions(unittest.TestCase):
    def test_facility_summary_remains_available_without_becoming_a_literal_clause(self):
        from app.business_review.c1_evidence import facility_scopes
        summary = {'facility_name': 'Synthetic A', 'summary': 'Synthetic semantic summary'}
        row = {'value': summary, 'cells': {'summary': {'value': summary['summary'],
            'sources': [{'page': 3, 'text': 'Original synthetic clause'}]}}, 'status': 'needs_review'}
        doc = SimpleNamespace(id=6, doc_code='FOL', type_code='FACILITY_LETTER', pdf_file=None,
            field_sources={}, field_verifications=[], fields={'facility_terms': [summary],
                '_parsing_current': {'fields': {'facility_terms': {'status': 'needs_review',
                    'machine': {'value': [summary], 'row_results': [row]}}}}})
        before = deepcopy(doc.fields)
        task = SimpleNamespace(id=1, task_code='SYNTHETIC', borrower='Synthetic',
            drawdown_currency='CNY', drawdown_amount='100', documents=[doc])
        captured = []
        def answer(state, questions, client):
            captured.append(deepcopy(client.authorized_documents))
            return {'items': {'R10S01': {'status': 'needs_review', 'reason': 'Synthetic', 'trace': []}}}
        finding = {'rule_id': 'R10S01', 'finding_id': 'R10S01', 'raw_status': 'warn', 'status': 'needs_review'}
        with patch('app.business_review.c1_rule_review.decide', side_effect=answer):
            review_rules(task, [finding], C1Client())
        self.assertEqual(captured[0][0]['machine_fields']['facility_terms']['row_results'], [row])
        self.assertEqual(facility_scopes([doc]), [])
        self.assertEqual(doc.fields, before)

    def test_citation_doubt_keeps_reported_risk_and_real_field_association(self):
        doc = {'doc_id': 5, 'doc_code': 'DD', 'fields': {'amount': '100'},
               'sources': {'amount': {'page': 1, 'text': 'Amount 100'}}}
        result = {'id': 'R17S01', 'status': 'fail', 'reason': 'Synthetic mismatch',
                  'risk_level': 'high', 'risk_reason': 'Synthetic material difference',
                  'related_fields': [{'doc_id': 5, 'field_key': 'amount'},
                                     {'doc_id': 999, 'field_key': 'amount'}],
                  'reminder': ['Check the other payment'],
                  'evidence_refs': [{'doc_code': 'DD', 'page': 1, 'text': 'not a source quote'}]}
        with patch('app.business_review.c1.run_business_analysis', return_value={'items': [result]}):
            row = decide(json.dumps({'documents': [doc]}), [Question('R17S01', 'Synthetic')], C1Client())['items']['R17S01']
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['risk_level'], 'high')
        self.assertEqual(row['risk_reason'], result['risk_reason'])
        self.assertEqual(row['related_fields'], [{'doc_id': 5, 'field_key': 'amount'}])
        self.assertEqual(row['reminder'], result['reminder'])
        self.assertEqual(row['trace'][-1]['original_result'], result)

    def test_current_selected_working_value_and_projection_reach_c1_together(self):
        proof = {'page': 2, 'text': 'Synthetic selected one-year term', 'bbox': None}
        doc = SimpleNamespace(id=5, doc_code='DD', type_code='DRAWDOWN_INSTRUCTION',
            pdf_file=None, field_sources={'interest_rate': proof}, field_verifications=[], fields={
                'interest_rate': 'LPR [1]/[5] year -3%',
                '_rule_fields': {'interest_rate': {'value': 'old five-year mapping', 'status': 'mapped'}},
                '_parsing_current': {'fields': {'interest_rate': {
                    'final_value': 'LPR [1]/[5] year -3%', 'status': 'needs_review', 'machine': {
                        'value': 'LPR (1 year) -3%', 'suggested_value': 'old alternate',
                        'verification_status': 'needs_review', 'reason': 'Synthetic selection',
                        'reminder': ['Confirm source mark'], 'issues': ['VISUAL_REVIEW_REQUIRED']}}}}})
        before = deepcopy(doc.fields)
        task = SimpleNamespace(id=1, task_code='SYNTHETIC', borrower='Task-only reference',
            drawdown_currency='CNY', drawdown_amount='100', documents=[doc])
        finding = {'rule_id': 'R10S01', 'finding_id': 'R10S01', 'raw_status': 'warn', 'status': 'needs_review'}
        captured = []
        def answer(state, questions, client):
            captured.append(json.loads(state))
            return {'items': {'R10S01': {'status': 'needs_review', 'reason': 'Synthetic', 'trace': []}}}
        with patch('app.business_review.c1_rule_review.decide', side_effect=answer):
            review_rules(task, [finding], C1Client())
        actual = captured[0]['documents'][0]
        self.assertEqual(actual['fields']['interest_rate'], 'LPR (1 year) -3%')
        self.assertEqual(actual['_rule_fields']['interest_rate']['value'], 'LPR (1 year) -3%')
        decision = actual['field_decisions']['interest_rate']
        self.assertEqual(decision['working_value'], 'LPR (1 year) -3%')
        self.assertEqual(decision['suggested_value'], 'old alternate')
        self.assertEqual(decision['verification_status'], 'needs_review')
        self.assertEqual(decision['reminder'], ['Confirm source mark'])
        self.assertEqual(doc.fields, before)

    def test_rate_substring_is_not_a_numeric_match(self):
        docs = DocBundle({'DRAWDOWN_INSTRUCTION': [{'interest_rate': '3%'}],
                          'FACILITY_LETTER': [{'interest_rate': '13%'}]})
        self.assertNotEqual(R10S02_InterestRateMatchesFOL().evaluate(docs).status, Status.PASS)

    def test_unparsed_rate_clause_is_not_a_proven_mismatch(self):
        docs = DocBundle({'DRAWDOWN_INSTRUCTION': [{'interest_rate': 'LPR (1 year) -3%'}],
                          'FACILITY_LETTER': [{'interest_rate': 'Interest agreed before each utilization.'}]})
        self.assertEqual(R10S02_InterestRateMatchesFOL().evaluate(docs).status, Status.WARN)

    def test_month_unit_language_does_not_create_false_failure(self):
        docs = DocBundle({'DRAWDOWN_INSTRUCTION': [{'interest_period': '1 month'}],
                          'FACILITY_LETTER': [{'interest_period': '1 month or 3 months'}]})
        self.assertEqual(R09S03_InterestPeriodInFOLOptions().evaluate(docs).status, Status.PASS)

    def test_html_character_reference_is_display_equivalent_without_losing_page(self):
        doc = {'doc_code': 'FOL', 'sources': {'clause': {'page': 3, 'text': 'Lender &amp; Borrower agree.'}}}
        ref = {'doc_code': 'FOL', 'page': 3, 'text': 'Lender & Borrower agree.'}
        self.assertTrue(_evidence_refs_supported([ref], [doc]))
        self.assertFalse(_evidence_refs_supported([{**ref, 'page': 2}], [doc]))

    def test_ready_nominal_limit_calculation_does_not_require_bbox(self):
        docs = DocBundle({'DRAWDOWN_INSTRUCTION': [{'amount': '200', 'currency': 'CNY'}],
            'FACILITY_LETTER': [{'_facility_context': {'status': 'ready', 'nominal_limit': {
                'amount': '100', 'currency': 'CNY', 'cells': {'amount': {'sources': [{'page': 7}]}}}}}]})
        result = R_DrawdownAmountWithinFacility().evaluate(docs)
        self.assertEqual(result.status, Status.FAIL)

    def test_unassociated_static_limit_is_a_reference_not_proven_violation(self):
        docs = DocBundle({'DRAWDOWN_INSTRUCTION': [{'amount': '200', 'currency': 'CNY'}],
            'FACILITY_LETTER': [{'facility_amount': '100', 'facility_currency': 'CNY'}]})
        self.assertEqual(R_DrawdownAmountWithinFacility().evaluate(docs).status, Status.WARN)

    def test_same_currency_alias_does_not_block_ready_nominal_comparison(self):
        docs = DocBundle({'DRAWDOWN_INSTRUCTION': [{'amount': '200', 'currency': 'CNY'}],
            'FACILITY_LETTER': [{'_facility_context': {'status': 'ready',
                'nominal_limit': {'amount': '100', 'currency': 'RMB'}}}]})
        self.assertEqual(R_DrawdownAmountWithinFacility().evaluate(docs).status, Status.FAIL)


if __name__ == '__main__':
    unittest.main()
