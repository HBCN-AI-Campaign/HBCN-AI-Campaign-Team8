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
)
from app.business_review.c1_rule_review import _checklist_rules, _source_rule, review_rules
from app.business_review.service import _finding


class NumberedRulesTests(unittest.TestCase):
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
