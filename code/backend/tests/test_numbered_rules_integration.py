"""Offline integration: new details use the existing C1, never a second AI path."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.rule_engine import run_all
from app.rule_engine.runner import build_bundle
from app.rule_engine.base import RULES, DocBundle, Status
from app.rule_engine.rules_v2 import (
    R17S01_PaymentTotalGteDrawdownSameCurrency,
    R17S02_PaymentTotalGteDrawdownFxConverted,
    R19S01_RemitterMatchesBorrower,
    R20S01_ContractNoCrossMatch,
    R03S01_FacilityLetterDateMatches,
    R25S06_PaymentDateNotLaterThanDrawdown,
)
from app.business_review.c1_rule_review import _checklist_rules, _source_rule, review_rules
from app.business_review.service import _finding


class NumberedRulesTests(unittest.TestCase):
    def test_payment_total_does_not_point_its_aggregate_at_the_first_original(self):
        bundle = DocBundle({'DRAWDOWN_INSTRUCTION': [{'currency': 'CNY', 'amount': '200'}],
                            'PAYMENT_INSTRUCTION': [{'currency': 'CNY', 'amount': '150'},
                                                    {'currency': 'CNY', 'amount': '50'}]},
                           meta_by_type={'PAYMENT_INSTRUCTION': [
                               {'doc_id': index, 'doc_code': f'PI-{index}',
                                'field_sources': {'amount': {'page': index, 'bbox': [0.1, 0.2, 0.4, 0.5]}}}
                               for index in (1, 2)]})
        for amount, expected in (('200', Status.PASS), ('201', Status.FAIL)):
            with self.subTest(amount=amount):
                bundle.by_type['DRAWDOWN_INSTRUCTION'][0]['amount'] = amount
                result = R17S01_PaymentTotalGteDrawdownSameCurrency().evaluate(bundle)
                self.assertEqual(result.status, expected)
                aggregate = next(row for row in result.detail if row[0] == '支付加总')
                self.assertIsNone(aggregate[3])
                sources = [row[3] for row in result.detail if row[3] and row[3].get('type_code') == 'PAYMENT_INSTRUCTION']
                self.assertEqual([(source['doc_code'], source['page']) for source in sources], [('PI-1', 1), ('PI-2', 2)])

    def test_remitter_comparison_reads_later_payments_and_keeps_their_own_sources(self):
        for names, expected in ((['Borrower Ltd', 'Other Ltd'], Status.WARN),
                                (['Borrower Ltd', None], Status.WARN),
                                (['Borrower Ltd', 'BORROWER LTD'], Status.PASS),
                                (['Other Ltd', 'Borrower Ltd'], Status.WARN)):
            with self.subTest(names=names):
                metas = [{'doc_id': index, 'doc_code': f'PI-{index}', 'pdf_file': f'pi-{index}.pdf',
                          'field_sources': {'remitter_name': {'page': index, 'bbox': [0.1, 0.2, 0.4, 0.5]}}}
                         for index in (1, 2)]
                bundle = DocBundle({'FACILITY_LETTER': [{'borrower': 'Borrower Ltd'}],
                                    'PAYMENT_INSTRUCTION': [{'remitter_name': name} for name in names]},
                                   meta_by_type={'PAYMENT_INSTRUCTION': metas})
                result = R19S01_RemitterMatchesBorrower().evaluate(bundle)
                self.assertEqual(result.status, expected)
                rows = [row for row in result.detail if row[3] and row[3].get('doc_code') == 'PI-2']
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][1], names[1])
                self.assertEqual(rows[0][3]['page'], 2)
                self.assertEqual(rows[0][3]['pdf_file'], 'pi-2.pdf')

    def test_referenced_facility_date_accepts_initial_or_latest_without_replacing_either(self):
        rule = R03S01_FacilityLetterDateMatches()
        for initial, latest, reference, expected in (
            ('2024-01-02', '2024-06-03', '2024-06-03', Status.PASS),
            ('2024-01-02', '2024-06-03', '2024-01-02', Status.PASS),
            ('2024-01-02', 'unreadable', '2024-01-02', Status.PASS),
            ('2024-01-02', 'unreadable', '2024-05-04', Status.WARN),
            ('unreadable', '2024-06-03', '2024-05-04', Status.WARN),
            (None, '2024-06-03', '2024-06-03', Status.PASS),
            ('2024-01-02', '2024-06-03', '2024-05-04', Status.FAIL),
            ('2024-01-02', None, '2024-05-04', Status.FAIL),
            (None, 'unreadable', '2024-05-04', Status.WARN),
        ):
            with self.subTest(initial=initial, latest=latest, reference=reference):
                bundle = DocBundle({'FACILITY_LETTER': [{'date': initial, 'latest_date': latest}],
                    'DRAWDOWN_INSTRUCTION': [{'facility_letter_date': reference}]})
                self.assertEqual(rule.evaluate(bundle).status, expected)

    def test_payment_date_gap_is_reviewable_and_does_not_fall_back_to_debit_date(self):
        for value in (None, '', '12/10/2024', 'not a date'):
            with self.subTest(value=value):
                bundle = DocBundle({'DRAWDOWN_INSTRUCTION': [{'drawdown_date': '2024-10-12'}],
                    'PAYMENT_INSTRUCTION': [{'payment_date': value, 'debit_date': '2024-10-12'}]})
                result = R25S06_PaymentDateNotLaterThanDrawdown().evaluate(bundle)
                self.assertEqual(result.status, Status.WARN)
                self.assertEqual(_finding(result)['status'], 'needs_review')

    def test_payment_date_comparison_preserves_equal_earlier_and_later_results(self):
        for payment, expected in (('2024-10-11', Status.PASS),
                                  ('2024-10-12', Status.PASS), ('2024-10-13', Status.FAIL)):
            with self.subTest(payment=payment):
                bundle = DocBundle({'DRAWDOWN_INSTRUCTION': [{'drawdown_date': '2024-10-12'}],
                    'PAYMENT_INSTRUCTION': [{'payment_date': payment}]})
                self.assertEqual(R25S06_PaymentDateNotLaterThanDrawdown().evaluate(bundle).status, expected)

    def test_explicit_null_projection_masks_a_stale_flat_value(self):
        doc = SimpleNamespace(type_code='FACILITY_LETTER', doc_code='FOL-1', id=1,
            fields={'facility_terms': [{'facility_name': 'stale value'}]},
            field_sources={}, pdf_file=None)
        projection = {'facility_terms': {'source_field_keys': ['facility_terms'],
            'value': None, 'status': 'conflict'}}
        with patch('app.business_review.verifications.effective_rule_projection', return_value=projection):
            bundle = build_bundle([doc])
        self.assertIn('facility_terms', bundle.by_type['FACILITY_LETTER'][0])
        self.assertIsNone(bundle.by_type['FACILITY_LETTER'][0]['facility_terms'])

    def test_all_86_details_cover_source_once_and_route_to_existing_c1(self):
        expected = {(group['id'], sub['seq']) for group in _checklist_rules().values()
                    for sub in group['sub_rules']}
        actual = {(_source_rule(rule.id)['business_group_id'],
                   _source_rule(rule.id)['source_definition']['sub_rules'][0]['seq']) for rule in RULES}
        self.assertEqual(actual, expected)
        self.assertEqual(len(RULES), 86)
        self.assertEqual(len({rule.id for rule in RULES}), 86)
        self.assertEqual({rule.rule_no for rule in RULES}, set(range(1, 34)))
        findings = [_finding(result) for result in run_all([]) if result.rule_no]
        task = SimpleNamespace(id=1, task_code='OFFLINE', borrower='fixture',
                               drawdown_currency='USD', drawdown_amount=None, documents=[])
        captured = []
        def decide(state, questions, client, **kwargs):
            captured.extend(json.loads(state)['rules'])
            return {'items': {q.id: {'status': 'needs_review', 'service_error': 'offline_failure',
                                    'reason': 'Offline technical failure', 'trace': []} for q in questions}}
        with patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            output = review_rules(task, findings, None)
        self.assertEqual(len(output['items']), 86)
        self.assertEqual(len(captured), 86)
        for finding in findings:
            self.assertEqual(finding['status'], 'needs_review')
            self.assertEqual(finding['c1_review']['service_error'], 'offline_failure')
            self.assertIn('rule_result_before_c1', finding)
        self.assertTrue(all(len(r['source_definition']['sub_rules']) == 1 for r in captured))

    def test_engine_has_no_ai_call_and_name_difference_stays_unresolved(self):
        bundle = DocBundle({'FACILITY_LETTER': [{'borrower': 'Borrower Ltd'}],
                            'PAYMENT_INSTRUCTION': [{'remitter_name': 'Borrower 贸易有限公司'}]})
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('second AI path')):
            self.assertEqual(R19S01_RemitterMatchesBorrower().evaluate(bundle).status, Status.WARN)
            run_all([])

    def test_invalid_sdk_reply_for_new_rule_is_technical_gap_not_fail(self):
        from app.business_review.c1 import C1Client
        client = C1Client()
        rule = next(rule for rule in RULES if rule.id == 'R19S01')
        result = rule.evaluate(DocBundle({'FACILITY_LETTER': [{'borrower': 'Source entity'}],
                                         'PAYMENT_INSTRUCTION': [{'remitter_name': 'Translated entity'}]}))
        finding = _finding(result)
        task = SimpleNamespace(id=1, task_code='OFFLINE', borrower='fixture',
                               drawdown_currency='USD', drawdown_amount=None, documents=[])
        with patch('app.business_review.c1.run_business_analysis', return_value={
                'items': [{'id': 'R19S01', 'equal': False, 'error': 'invalid_item'}]}):
            review_rules(task, [finding], client)
        self.assertEqual(finding['status'], 'needs_review')
        self.assertEqual(finding['c1_review']['service_error'], 'invalid_sdk_item')

    def test_number_prefix_is_preserved_but_formatting_is_normalized(self):
        bundle = DocBundle({'COMMERCIAL_CONTRACT': [{'contract_no': 'AB-CDEF2025-OCT 28'}],
                            'WAYBILL': [{'contract_no': 'XY-CDEF2025-OCT28'}]})
        self.assertEqual(R20S01_ContractNoCrossMatch().evaluate(bundle).status, Status.FAIL)
        bundle.by_type['WAYBILL'][0]['contract_no'] = 'AB CDEF2025 OCT28'
        self.assertEqual(R20S01_ContractNoCrossMatch().evaluate(bundle).status, Status.PASS)

    def test_cross_currency_cannot_use_demo_rate_and_missing_amount_is_not_zero(self):
        bundle = DocBundle({'DRAWDOWN_INSTRUCTION': [{'currency': 'USD', 'amount': '100'}],
                            'PAYMENT_INSTRUCTION': [{'currency': 'CNY', 'amount': '720'}]})
        self.assertEqual(R17S02_PaymentTotalGteDrawdownFxConverted().evaluate(bundle).status, Status.WARN)
        bundle.by_type['DRAWDOWN_INSTRUCTION'][0]['currency'] = 'CNY'
        bundle.by_type['DRAWDOWN_INSTRUCTION'][0]['amount'] = None
        self.assertEqual(R17S01_PaymentTotalGteDrawdownSameCurrency().evaluate(bundle).status, Status.WARN)

    def test_historical_test_import_does_not_register_a_second_engine(self):
        from app.rule_engine import rules
        self.assertEqual(len(RULES), 86)


class NumberedRuleMigrationTests(unittest.TestCase):
    def test_upgrade_existing_and_fresh_database(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        import importlib.util
        from sqlalchemy import create_engine, inspect, text
        path = Path(__file__).resolve().parents[1] / 'business_migrations/versions/003_numbered_rules.py'
        spec = importlib.util.spec_from_file_location('numbered_migration', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for fresh in (False, True):
            engine = create_engine('sqlite://')
            try:
                with engine.begin() as connection:
                    if fresh:
                        from app.database import Base
                        Base.metadata.create_all(connection)
                    else:
                        connection.execute(text('CREATE TABLE check_results (id INTEGER PRIMARY KEY, status VARCHAR(4))'))
                        connection.execute(text("INSERT INTO check_results VALUES (1, 'pass')"))
                    with Operations.context(MigrationContext.configure(connection)):
                        module.upgrade()
                    self.assertTrue({'rule_no', 'sub_no'} <= {
                        c['name'] for c in inspect(connection).get_columns('check_results')})
                    if not fresh:
                        self.assertEqual(connection.execute(text('SELECT status, rule_no, sub_no FROM check_results')).one(),
                                         ('pass', 0, 0))
            finally:
                engine.dispose()
