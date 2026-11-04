"""Isolated synthetic contract checks; no services or real documents."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client, Question, _group_result_issue, decide
from app.business_review.read_projection import display_review


class DiagnosticDisplayTests(unittest.TestCase):
    def test_numbered_single_rule_uses_its_own_validated_top_answer(self):
        rule = {'rule_id': 'R11S04', 'source_definition': {
            'id': 'R11S04', 'sub_rules': [{'seq': 4}]}}
        item = {'id': 'R11S04', 'status': 'needs_review',
                'reason': 'Synthetic missing business fact', 'reminder': ['Check the fact'],
                'subrule_results': []}
        with patch('app.business_review.c1.run_business_analysis', return_value={'items': [item]}):
            row = decide(json.dumps({'rules': [rule]}),
                         [Question('R11S04', 'Synthetic numbered item')], C1Client())['items']['R11S04']
        self.assertEqual(row['reason'], item['reason'])
        self.assertEqual(row['reminder'], item['reminder'])
        self.assertNotIn('analysis_diagnostics', row)
        self.assertEqual(row['subrule_results'], [])

    def test_multi_subrule_and_mismatched_numbered_identity_still_require_coverage(self):
        item = {'id': 'R11S04', 'status': 'needs_review', 'subrule_results': []}
        for definition in (
            {'id': 'R11S04', 'sub_rules': [{'seq': 4}, {'seq': 5}]},
            {'id': 'R11S03', 'sub_rules': [{'seq': 4}]},
            {'id': 'R11S04', 'sub_rules': [{'seq': 3}]},
        ):
            with self.subTest(definition=definition):
                self.assertEqual(_group_result_issue(item, {'rule_id': 'R11S04',
                    'source_definition': definition}, []), 'incomplete_group_result')
        nested = {**item, 'subrule_results': [{'seq': 99, 'status': 'needs_review', 'reason': 'Synthetic'}]}
        self.assertEqual(_group_result_issue(nested, {'rule_id': 'R11S04',
            'source_definition': {'id': 'R11S04', 'sub_rules': [{'seq': 4}]}}, []), 'incomplete_group_result')

    def test_source_diagnostic_does_not_append_to_business_text(self):
        item = {'id': 'group', 'status': 'needs_review', 'reason': 'Synthetic evidence gap',
                'reminder': ['Supply the actual fact'], 'subrule_results': []}
        with patch('app.business_review.c1.run_business_analysis', return_value={'items': [item]}):
            row = decide(json.dumps({'rules': [{'rule_id': 'group',
                'source_definition': {'sub_rules': [{'seq': 1}, {'seq': 2}]}}]}),
                [Question('group', 'Synthetic group')], C1Client())['items']['group']
        self.assertEqual(row['reason'], item['reason'])
        self.assertEqual(row['reminder'], item['reminder'])
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['analysis_diagnostics'][0]['code'], 'incomplete_group_result')
        self.assertEqual(row['trace'][-1]['original_result'], item)

    def legacy(self):
        message = 'SDK子规则结果缺失或格式不完整'
        original = {'status': 'pass', 'reason': 'Synthetic business explanation', 'reminder': 'Check original fact'}
        reason = original['reason'] + '；待核实：' + message
        return {'status': 'needs_review', 'why': reason, 'reason': reason,
                'reminder': [original['reminder'], message], 'c1_review': {
                    'status': 'needs_review', 'reason': reason, 'reminder': [original['reminder'], message],
                    'subrule_results': [], 'trace': [{'analysis_issue': 'incomplete_group_result',
                        'original_result': original}]}}, original

    def test_legacy_display_restores_exact_append_without_changing_audit_or_verdict(self):
        finding, original = self.legacy()
        saved = deepcopy(finding)
        rows, _ = display_review([finding], {})
        row = rows[0]
        self.assertEqual(row['reason'], original['reason'])
        self.assertEqual(row['why'], original['reason'])
        self.assertEqual(row['reminder'], [original['reminder']])
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['c1_review']['status'], 'needs_review')
        self.assertEqual(row['c1_review']['subrule_results'], [])
        self.assertEqual(row['c1_review']['analysis_diagnostics'][0]['code'], 'incomplete_group_result')
        self.assertEqual(finding, saved)
        self.assertEqual(display_review(rows, {})[0], rows)

    def test_model_written_similar_text_is_never_deleted(self):
        finding, _ = self.legacy()
        finding['c1_review']['reason'] += ' Additional business concern'
        saved = deepcopy(finding)
        row = display_review([finding], {})[0][0]
        for key in ('why', 'reason', 'reminder'):
            self.assertEqual(row[key], saved[key])
        self.assertEqual(row['c1_review']['reason'], saved['c1_review']['reason'])
        self.assertEqual(finding, saved)

    def test_legacy_rule_references_are_unknown_and_preserved_for_display(self):
        finding = {'status': 'needs_review', 'evidence_refs': [
            {'doc_code': 'FOL', 'page': 28, 'text': 'Old quote',
             'source': {'doc_code': 'FOL', 'page': 28, 'bbox': [0.1, 0.1, 0.4, 0.2]}}],
            'c1_review': {'status': 'needs_review', 'evidence_refs': [
                {'doc_code': 'FOL', 'page': 28, 'text': 'Old quote'}],
                'subrule_results': [{'seq': 1, 'status': 'needs_review',
                    'evidence_refs': [{'doc_code': 'FOL', 'page': 28, 'text': 'Old subrule quote'}]}]}}
        saved = deepcopy(finding)
        row = display_review([finding], {})[0][0]
        for refs in (row['evidence_refs'], row['c1_review']['evidence_refs'],
                     row['c1_review']['subrule_results'][0]['evidence_refs']):
            self.assertEqual(refs[0]['verification_status'], 'unknown')
            self.assertIn('未知', refs[0]['verification_note'])
        self.assertEqual(row['evidence_refs'][0]['text'], 'Old quote')
        self.assertNotIn('page', row['evidence_refs'][0])
        self.assertNotIn('bbox', row['evidence_refs'][0])
        self.assertNotIn('page', row['evidence_refs'][0]['source'])
        self.assertNotIn('bbox', row['evidence_refs'][0]['source'])
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(finding, saved)

    def test_verified_and_unverified_notes_render_in_legacy_reference_string_shape(self):
        finding = {'status': 'needs_review', 'evidence_refs': [
            {'doc_code': 'FOL', 'page': 28, 'text': 'Quote',
             'verification_status': 'verified', 'source_kind': 'original_ocr_quote',
             'verification_note': '已匹配原件 OCR 引文'},
            {'doc_code': 'FOL', 'page': 28, 'text': 'Candidate quote',
             'verification_status': 'unverified', 'source_kind': 'unverified_reference',
             'verification_note': '未核实：无原件逐字依据'}]}
        row = display_review([finding], {})[0][0]
        self.assertEqual([ref['verification_status'] for ref in row['evidence_refs']], ['verified', 'unverified'])
        self.assertEqual([ref['verification_note'] for ref in row['evidence_refs']],
                         ['已匹配原件 OCR 引文', '未核实：无原件逐字依据'])


if __name__ == '__main__':
    unittest.main()
