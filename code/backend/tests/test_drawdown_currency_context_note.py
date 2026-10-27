"""Offline currency computation with and without facility context reminders."""
import unittest

from app.rule_engine.base import DocBundle, Status
from app.rule_engine.rules import R_DrawdownCurrencyInFacilityScope


class DrawdownCurrencyContextNoteTests(unittest.TestCase):
    def test_unscoped_currency_pass_and_fail_need_no_context_note(self):
        for currency, status in [('CNY', Status.PASS), ('USD', Status.FAIL)]:
            with self.subTest(currency=currency):
                result = R_DrawdownCurrencyInFacilityScope().evaluate(DocBundle({
                    'DRAWDOWN_INSTRUCTION': [{'currency': currency, 'tranche': 'synthetic tranche'}],
                    'FACILITY_LETTER': [{'allowed_currencies': ['CNY']}],
                }))
                self.assertEqual(result.status, status)
                self.assertNotIn('仅作提示', result.why)

    def test_unscoped_and_incomplete_currency_keep_context_reminder(self):
        cases = [
            ({'currency': 'CNY'}, {'allowed_currencies': ['CNY']}, Status.PASS),
            ({'currency': 'USD'}, {'allowed_currencies': ['CNY']}, Status.FAIL),
            ({'currency': 'CNY'}, {}, Status.WARN),
            ({'tranche': 'synthetic'}, {'allowed_currencies': ['CNY']}, Status.WARN),
            ({'currency': 'CNY'}, {'utilization_currency': 'any currency agreed by lender'}, Status.WARN),
            ({'currency': 'CNY'}, {'facility_terms': []}, Status.WARN),
        ]
        for dd, fol, expected in cases:
            with self.subTest(dd=dd, fol=fol):
                result = R_DrawdownCurrencyInFacilityScope().evaluate(DocBundle({
                    'DRAWDOWN_INSTRUCTION': [dd],
                    'FACILITY_LETTER': [{**fol, '_facility_context': {
                        'status': 'needs_review', 'reminder': 'synthetic unresolved association'}}],
                }))
                self.assertEqual(result.status, expected)
                self.assertIn('synthetic unresolved association', result.why)
                self.assertIn('仅作提示', result.why)
                self.assertFalse(result.automation_blocked)

    def test_scoped_currency_keeps_computation_with_and_without_reminder(self):
        for ready in (True, False):
            for currency, status in [('CNY', Status.PASS), ('USD', Status.FAIL)]:
                with self.subTest(ready=ready, currency=currency):
                    context = {'status': 'ready' if ready else 'needs_review',
                        'reminder': 'synthetic unresolved association',
                        'term_application': {'status': 'accepted' if ready else 'needs_review',
                            'facility_name': 'synthetic facility', 'facts': {
                                'permitted_currencies': {
                                    'status': 'accepted' if ready else 'needs_review',
                                    'value': {'currencies': ['CNY']}}}}}
                    result = R_DrawdownCurrencyInFacilityScope().evaluate(DocBundle({
                        'DRAWDOWN_INSTRUCTION': [{'currency': currency}],
                        'FACILITY_LETTER': [{'_facility_context': context}],
                    }))
                    self.assertEqual(result.status, status)
                    self.assertEqual('仅作提示' in result.why, not ready)
                    self.assertEqual('synthetic unresolved association' in result.why, not ready)
                    self.assertFalse(result.automation_blocked)


if __name__ == '__main__':
    unittest.main()
