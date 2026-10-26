"""Offline synthetic regressions; no paid calls or original documents."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.c1_workflow import run_c1
from app.business_review.service import _candidate_comparisons, _finding, _has_complete_source_location
from app.rule_engine.base import DocBundle
from app.rule_engine.rules import R_PaymentSumCoversDrawdown, R_SupportingGoodsFolPurpose


PAYMENT = 'DRAWDOWN_VS_PAYMENT__AMOUNT'
GOODS_FOL = 'SUPPORTING__GOODS_FOL_PURPOSE'
SOURCE = {'page': 1, 'bbox': [10, 10, 80, 30]}


def candidate_doc(kind, values):
    return SimpleNamespace(type_code=kind, doc_code=kind, pdf_file=None, field_sources={},
        fields={**{key: None for key in values}, '_parsing': {'fields': {
            key: {'status': 'unknown', 'machine': {'suggested_value': value, 'source': SOURCE}}
            for key, value in values.items()}}})


class PaymentCoverageTests(unittest.TestCase):
    def evaluate(self, dd, *payments):
        return R_PaymentSumCoversDrawdown().evaluate(DocBundle({
            'DRAWDOWN_INSTRUCTION': [dd], 'PAYMENT_INSTRUCTION': list(payments)}))

    def test_missing_currency_or_amount_is_not_fx_or_zero(self):
        for payment in ({'amount': 440593.46}, {'currency': 'CNY'},
                        {'amount': 'N/A', 'currency': 'CNY'}):
            result = self.evaluate({'amount': 12000000, 'currency': 'CNY'}, payment)
            self.assertEqual(result.status.value, 'warn')
            self.assertTrue(result.automation_blocked)
            self.assertIn('缺少可比较字段', result.why)
            self.assertNotIn('[专项]', result.why)
        self.assertEqual(self.evaluate({'currency': 'CNY'}, {'amount': 1, 'currency': 'CNY'}).status.value, 'warn')

    def test_same_currency_gap_and_coverage_and_real_fx(self):
        dd = {'amount': 12000000, 'currency': 'CNY'}
        result = self.evaluate(dd, {'amount': 440593.46, 'currency': 'CNY'})
        self.assertEqual(result.status.value, 'fail')
        self.assertIn('11,559,406.54', result.why)
        self.assertEqual(self.evaluate(dd, {'amount': 440593.46, 'currency': 'CNY'},
            {'amount': 11559406.54, 'currency': 'CNY'}).status.value, 'pass')
        fx = self.evaluate(dd, {'amount': 440593.46, 'currency': 'USD'})
        self.assertEqual(fx.status.value, 'skip')
        self.assertIn('[专项]', fx.why)

    def test_candidate_currency_enables_reference_without_promoting_fact(self):
        docs = [candidate_doc('DRAWDOWN_INSTRUCTION', {'amount': 12000000, 'currency': 'CNY'}),
                candidate_doc('PAYMENT_INSTRUCTION', {'amount': 440593.46, 'currency': 'CNY'})]
        original = copy.deepcopy([d.fields for d in docs])
        finding = {'rule_id': PAYMENT, 'status': 'needs_review', 'requires_resolution': True}
        _candidate_comparisons(SimpleNamespace(documents=docs), [finding])
        self.assertFalse(finding['candidate_reference']['value'])
        self.assertEqual(finding['candidate_reference']['value_origin'], 'code')
        self.assertIn('11,559,406.54', finding['candidate_reference']['why'])
        self.assertEqual(finding['status'], 'needs_review')
        self.assertEqual([d.fields for d in docs], original)
        docs[1].fields['_parsing']['fields'].pop('currency')
        missing = {'rule_id': PAYMENT, 'status': 'needs_review'}
        _candidate_comparisons(SimpleNamespace(documents=docs), [missing])
        self.assertIsNone(missing['candidate_reference']['value'])
        self.assertIn('支付指令第1笔币种', missing['candidate_reference']['why'])


class GoodsFolReferenceTests(unittest.TestCase):
    def test_independent_rule_executes_with_scopes_without_using_purpose_coverage(self):
        docs = [candidate_doc('COMMERCIAL_CONTRACT', {'goods_or_service': 'steel coils'}),
                candidate_doc('FACILITY_LETTER', {'purpose': 'purchase of raw materials'}),
                candidate_doc('DRAWDOWN_INSTRUCTION', {'facility': 'revolving loan'})]
        finding = _finding(R_SupportingGoodsFolPurpose().evaluate(DocBundle({
            'COMMERCIAL_CONTRACT': [{'goods_or_service': 'steel coils'}],
            'FACILITY_LETTER': [{'purpose': 'purchase of raw materials'}]})))
        scopes = [dict(scope_id='loan28', doc_code='FACILITY_LETTER', field_key='facility_terms',
            facility_name='revolving loan', clause_heading='Purpose', clause_text='purchase of raw materials',
            scope={'pages': [28]}, verification_status='unverified', issues=[],
            cells={'clause_text': {'sources': [{**SOURCE, 'page': 28}]}})]
        original = copy.deepcopy([d.fields for d in docs])
        for answer in (True, False, None):
            current = copy.deepcopy(finding)
            captured = []
            def decide(state, questions, client):
                captured.append(json.loads(state))
                self.assertEqual(questions[0].id, GOODS_FOL)
                return {'items': {GOODS_FOL: {'value': answer, 'reason': 'synthetic independent answer', 'stage': 'jev'}}}
            with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                 patch('app.business_review.c1_workflow.facility_scopes', return_value=scopes), \
                 patch('app.business_review.c1_workflow.C1Client'), \
                 patch('app.business_review.c1_workflow.decide', side_effect=decide):
                result = run_c1(SimpleNamespace(documents=docs), [current], _has_complete_source_location)
            self.assertEqual(result['executed_nodes'], 1)
            self.assertEqual(captured[0]['facility_scopes'], scopes)
            self.assertEqual(captured[0]['scope_request'][0]['value'], 'revolving loan')
            self.assertEqual(current['candidate_reference']['value'], answer)
            self.assertEqual(current['status'], 'needs_review')
        self.assertEqual([d.fields for d in docs], original)

    def test_multiple_fol_clauses_do_not_replace_missing_goods(self):
        docs = [candidate_doc('FACILITY_LETTER', {'purpose': 'purchase of raw materials'})]
        finding = _finding(R_SupportingGoodsFolPurpose().evaluate(DocBundle({})))
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client') as client:
            result = run_c1(SimpleNamespace(documents=docs), [finding], _has_complete_source_location)
        client.assert_not_called()
        self.assertEqual(result['executed_nodes'], 0)
        self.assertIn('evidence_incomplete', [s['code'] for s in result['skipped']])


if __name__ == '__main__':
    unittest.main()
