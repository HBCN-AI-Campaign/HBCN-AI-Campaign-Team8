import ast
import unittest
from pathlib import Path

from app.business_review.risk_baseline import _catalog, rule_risk_baseline


class RiskBaselineTests(unittest.TestCase):
    def test_every_registered_numbered_detail_has_exactly_one_baseline(self):
        source = Path(__file__).resolve().parents[1] / 'app/rule_engine/rules_v2.py'
        rule_ids = []
        for node in ast.parse(source.read_text(encoding='utf-8')).body:
            if isinstance(node, ast.ClassDef):
                for statement in node.body:
                    if (isinstance(statement, ast.Assign) and
                            isinstance(statement.targets[0], ast.Name) and
                            statement.targets[0].id == 'id'):
                        rule_ids.append(ast.literal_eval(statement.value))
        assigned = [rid for group in _catalog()['levels'].values() for rid in group['rule_ids']]
        self.assertEqual(len(rule_ids), 86)
        self.assertCountEqual(assigned, rule_ids)
        self.assertEqual(len(assigned), len(set(assigned)))
        self.assertEqual(rule_risk_baseline('R08S02')['level'], 'high')
        self.assertEqual(rule_risk_baseline('R13S01')['level'], 'medium')
        self.assertEqual(rule_risk_baseline('R31S03')['level'], 'medium')
        self.assertEqual(rule_risk_baseline('R01S03')['level'], 'low')
        self.assertIsNone(rule_risk_baseline('PARSING_READY'))
