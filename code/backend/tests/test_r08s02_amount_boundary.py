"""Offline R08S02 seam regression; no C1, database or external services."""
import socket
import unittest
from unittest.mock import patch

from app.rule_engine.base import DocBundle, RULES, Status
from app.rule_engine.rules import R_DrawdownAmountWithinFacility
from app.rule_engine.rules_v2 import R08S02_AmountWithinFacility


def bundle(amount='12', currency='USD', limit='60', limit_currency='USD', context=None):
    fol = {'facility_amount': limit, 'facility_currency': limit_currency}
    if context is not None:
        fol['_facility_context'] = context
    return DocBundle({'DRAWDOWN_INSTRUCTION': [{'amount': amount, 'currency': currency}],
                      'FACILITY_LETTER': [fol]}, {
        'DRAWDOWN_INSTRUCTION': [{'doc_id': 21, 'field_sources': {
            'amount': {'page': 1, 'bbox': [0, 0, 1, 1]}}}],
        'FACILITY_LETTER': [{'doc_id': 22, 'field_sources': {
            'facility_amount': {'page': 2, 'bbox': [0, 0, 1, 1]}}}],
    })


class R08S02BoundaryTests(unittest.TestCase):
    def setUp(self):
        network = patch.object(socket.socket, 'connect', side_effect=AssertionError('offline only'))
        network.start()
        self.addCleanup(network.stop)
        self.rule = R08S02_AmountWithinFacility()

    def test_cross_currency_never_passes_on_raw_numbers(self):
        result = self.rule.evaluate(bundle('12000000', 'CNY', '60000000', 'USD'))
        self.assertEqual(result.status, Status.WARN)
        self.assertIn('暂不比较金额大小', result.why)

    def test_missing_currency_never_proves_within_limit(self):
        for ccy, limit_ccy in [(None, 'USD'), ('USD', None), (None, None)]:
            with self.subTest(currency=ccy, limit_currency=limit_ccy):
                self.assertEqual(self.rule.evaluate(bundle(currency=ccy, limit_currency=limit_ccy)).status, Status.WARN)

    def test_invalid_or_missing_amount_never_becomes_zero(self):
        for amount in [None, '', 'unknown', 'NaN', 'Infinity', '12oops']:
            with self.subTest(amount=amount):
                result = self.rule.evaluate(bundle(amount=amount))
                self.assertEqual(result.status, Status.WARN)
                self.assertIn('不能作为零', result.why)
        self.assertEqual(self.rule.evaluate(bundle(limit='unknown')).status, Status.WARN)

    def test_same_currency_within_nominal_limit_does_not_prove_available_balance(self):
        result = self.rule.evaluate(bundle())
        self.assertEqual(result.status, Status.WARN)
        self.assertIn('仅数值比较为未超过静态参考', result.why)
        self.assertIn('不能据此认定超限或剩余可用余额', result.why)
        self.assertIn('非可用余额', str(result.detail))
        self.assertEqual(result.detail[0][3]['field_key'], 'amount')
        self.assertEqual(result.detail[1][3]['field_key'], 'facility_amount')
        self.assertEqual(result.detail[1][3]['doc_id'], 22)

    def test_clear_same_currency_excess_remains_a_calculated_failure(self):
        context = {'status': 'ready', 'nominal_limit': {'amount': '60', 'currency': 'USD'}}
        result = self.rule.evaluate(bundle(amount='60.01', context=context))
        self.assertEqual(result.status, Status.FAIL)
        self.assertIn('60.01 USD', result.why)
        self.assertIn('60.00 USD', result.why)

    def test_ready_selected_nominal_limit_and_source_override_aggregate_limit(self):
        context = {'status': 'ready', 'nominal_limit': {'amount': '10', 'currency': 'USD',
            'cells': {'amount': {'sources': [{'page': 8, 'bbox': [0, 0, 1, 1]}]}}}}
        result = self.rule.evaluate(bundle(context=context))
        self.assertEqual(result.status, Status.FAIL)
        self.assertEqual(result.detail[1][3]['field_key'], 'borrower_allocations')
        self.assertEqual(result.detail[1][3]['page'], 8)
        context['nominal_limit']['currency'] = 'CNY'
        self.assertEqual(self.rule.evaluate(bundle(context=context)).status, Status.WARN)

    def test_registered_v2_identity_and_legacy_computation_are_preserved(self):
        registered = [rule for rule in RULES if rule.id == 'R08S02']
        self.assertEqual(len(registered), 1)
        self.assertEqual((registered[0].rule_no, registered[0].sub_no), (8, 2))
        self.assertFalse(any(rule.id == R_DrawdownAmountWithinFacility.id for rule in RULES))
        for docs in [bundle(), bundle(currency='CNY'), bundle(amount='100')]:
            actual = self.rule.evaluate(docs)
            previous = R_DrawdownAmountWithinFacility().evaluate(docs)
            self.assertEqual((actual.rule_id, actual.rule_name, actual.dimension),
                             ('R08S02', self.rule.name, 'A'))
            for field in ['status', 'why', 'suggestion', 'detail']:
                self.assertEqual(getattr(actual, field), getattr(previous, field))


if __name__ == '__main__':
    unittest.main()
