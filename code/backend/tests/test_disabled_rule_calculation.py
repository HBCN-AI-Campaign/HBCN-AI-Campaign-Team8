"""Offline checks: disabled revisions never enter deterministic evaluation."""
from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from app.business_review.orchestration import evaluate_snapshot
from app.business_review.service import _finding
from app.business_review.transaction_groups import scope_findings
from app.rule_engine.base import RuleResult, Status
from app.rule_engine.rules_v2 import R20S01_ContractNoCrossMatch
from app.rule_engine.runner import run_all


RULE_ID = 'R20S01'


def snapshot(enabled):
    return {'rules': {RULE_ID: {'enabled': enabled}}}


def document(identity, kind, contract_no):
    return NS(id=identity, type_code=kind, doc_code=f'{kind}-{identity}',
              fields={'contract_no': contract_no}, field_sources={}, field_verifications=[])


class DisabledRuleCalculationTests(unittest.TestCase):
    def test_toggle_stops_calculation_and_reenable_restores_it(self):
        rule = R20S01_ContractNoCrossMatch()
        answer = RuleResult(RULE_ID, rule.name, rule.dimension, Status.FAIL, why='Synthetic difference')
        with patch('app.rule_engine.runner.RULES', [rule]), \
                patch.object(rule, 'evaluate', return_value=answer) as calculate, \
                patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('No model')) as model:
            self.assertEqual(run_all([], rule_snapshot=snapshot(True))[0].status, Status.FAIL)
            calculate.assert_called_once()
            calculate.reset_mock()
            disabled = run_all([], rule_snapshot=snapshot(False))[0]
            calculate.assert_not_called()
            self.assertEqual(disabled.status, Status.SKIP)
            self.assertEqual(disabled.detail, [])
            self.assertIn('未执行', disabled.why)
            self.assertEqual(run_all([], rule_snapshot=snapshot(True))[0].status, Status.FAIL)
            calculate.assert_called_once()
            model.assert_not_called()

    def test_two_payments_skip_every_instance_without_touching_originals(self):
        task = NS(documents=[document(1, 'PAYMENT_INSTRUCTION', 'A'),
            document(2, 'COMMERCIAL_CONTRACT', 'A'), document(3, 'PROFORMA_INVOICE', 'A'),
            document(4, 'PAYMENT_INSTRUCTION', 'B'), document(5, 'COMMERCIAL_CONTRACT', 'B'),
            document(6, 'PROFORMA_INVOICE', 'B')])
        groups = [{'scope_id': f'payment:{payment}', 'payment_doc_id': payment,
                   'association_source': 'maker', 'relations': [
                       {'from_doc_id': payment, 'to_doc_id': payment + 1, 'association_status': 'supported'},
                       {'from_doc_id': payment + 2, 'to_doc_id': payment + 1, 'association_status': 'supported'}]}
                  for payment in (1, 4)]
        receipt = {'groups': groups, 'input_basis': 'fixture-only'}
        original = [_finding(RuleResult(RULE_ID, 'Synthetic', 'A', Status.FAIL,
                                       why='Previous rule result', detail=[['fixture', 'old', 'fail']]))]
        before = deepcopy(original)
        with patch.object(R20S01_ContractNoCrossMatch, 'evaluate',
                          side_effect=AssertionError('Disabled calculation')) as calculate, \
                patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('No model')) as model:
            rows = scope_findings(task, original, receipt, rule_snapshot=snapshot(False))
            calculate.assert_not_called()
            model.assert_not_called()
        self.assertEqual([row['document_ids'] for row in rows], [[1, 2, 3], [4, 5, 6]])
        self.assertEqual([row['raw_status'] for row in rows], ['skip', 'skip'])
        self.assertTrue(all(row['evidence'] == [] and '未执行' in row['why'] for row in rows))
        self.assertEqual(original, before)
        with patch.object(R20S01_ContractNoCrossMatch, 'evaluate', return_value=RuleResult(
                RULE_ID, 'Synthetic', 'A', Status.PASS)) as calculate:
            rows = scope_findings(task, original, receipt, rule_snapshot=snapshot(True))
        self.assertEqual(calculate.call_count, 2)
        self.assertEqual([row['raw_status'] for row in rows], ['pass', 'pass'])

    def test_worker_passes_captured_revision_to_calculations(self):
        task = NS(documents=[], task_code='fixture-only')
        frozen = snapshot(False)
        with patch('app.business_review.orchestration.run_all', return_value=[]) as calculate, \
                patch('app.business_review.orchestration.evaluate_review', return_value=([], {})), \
                patch('app.business_review.orchestration.report_progress'):
            evaluate_snapshot(task, None, 1, run_models=False, rule_snapshot=frozen)
        calculate.assert_called_once_with([], rule_snapshot=frozen)


if __name__ == '__main__':
    unittest.main()
