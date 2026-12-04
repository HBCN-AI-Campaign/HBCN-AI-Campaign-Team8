"""Read-only projection examples; no model calls or business database writes."""
from copy import deepcopy
import unittest

from app.business_review.c1 import ANALYSIS_ISSUE_MESSAGES
from app.business_review.read_projection import display_review
from app.business_review.review_summary import build_review_summary, summary_section


def legacy_finding(code='unsupported_evidence', *, subrules=None):
    original = {'id': 'SYNTHETIC', 'status': 'pass', 'reason': '独立业务初判通过',
                'reminder': '', 'risk_level': 'low', 'subrule_results': []}
    reason = original['reason'] + '；待核实：' + ANALYSIS_ISSUE_MESSAGES[code]
    finding = {'finding_id': 'SYNTHETIC', 'rule_id': 'SYNTHETIC', 'status': 'needs_review',
        'requires_resolution': True,
        'reason': reason, 'why': reason, 'reminder': [ANALYSIS_ISSUE_MESSAGES[code]],
        'c1_review': {'status': 'needs_review', 'reason': reason,
            'reminder': [ANALYSIS_ISSUE_MESSAGES[code]],
            'trace': [{'analysis_issue': code, 'original_result': original}]}}
    if subrules is not None:
        finding['rule_revision'] = {'rule_id': 'SYNTHETIC', 'sub_no': 7,
            'source_mapping': {'mapping_kind': 'numbered_workbook_detail',
                'source_definition': {'sub_rules': subrules}}}
    return finding


class ReviewSummaryTests(unittest.TestCase):
    def test_identical_guarantee_statements_merge_only_within_the_same_subject(self):
        common = {'rule_name': '担保范围', 'status': 'needs_review', 'reason': '缺身份证明',
            'review_issue': 'missing_evidence', 'summary_issue_key': 'identity',
            'summary_issue_reason': '缺身份证明'}
        rows = [{**common, 'finding_id': 'a1', 'subject_id': 'a', 'subject_label': '甲'},
                {**common, 'finding_id': 'a2', 'subject_scope': {'id': 'a'}, 'subject_label': '甲'},
                {**common, 'finding_id': 'b1', 'subject_scope': {'id': 'b'}, 'subject_label': '乙'}]
        section = summary_section(rows)
        self.assertEqual([row['finding_ids'] for row in section['items']], [['a1', 'a2'], ['b1']])
        self.assertEqual(section['items'][1]['affected_checks'], [
            {'finding_id': 'b1', 'name': '担保范围', 'subject_label': '乙'}])

    def test_citation_only_recovers_saved_model_verdict_without_mutating_history(self):
        original = legacy_finding()
        snapshot = deepcopy(original)
        row = display_review([original], {})[0][0]
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(row['stored_status'], 'needs_review')
        self.assertEqual(row['risk_level'], 'low')
        self.assertFalse(row['requires_resolution'])
        self.assertEqual(original, snapshot)
        self.assertEqual(row['c1_review']['analysis_diagnostics'][0]['code'], 'unsupported_evidence')
        original['reason'] = '人工已更新判断，不能覆盖'
        self.assertEqual(display_review([original], {})[0][0]['status'], 'needs_review')

    def test_recovered_pass_keeps_actual_hard_difference_and_evidence_blockers(self):
        for boundary in ({'hard_rule_difference': True}, {'automation_blocked': True}):
            original = {**legacy_finding(), **boundary}
            row = display_review([original], {})[0][0]
            self.assertEqual(row['status'], 'pass')
            self.assertTrue(row['requires_resolution'])

    def test_normal_pass_stale_action_flag_is_removed_without_ignoring_hard_boundary(self):
        rows = display_review([
            {'status': 'pass', 'requires_resolution': True, 'completion_blocked_reason': 'stale'},
            {'status': 'not_applicable', 'requires_resolution': True},
            {'status': 'pass', 'requires_resolution': True, 'hard_rule_difference': True},
        ], {})[0]
        self.assertFalse(rows[0]['requires_resolution'])
        self.assertIsNone(rows[0]['completion_blocked_reason'])
        self.assertFalse(rows[1]['requires_resolution'])
        self.assertTrue(rows[2]['requires_resolution'])

    def test_single_independent_subrule_empty_array_is_only_format_diagnostic(self):
        row = legacy_finding('incomplete_group_result', subrules=[{'seq': 7}])
        self.assertEqual(display_review([row], {})[0][0]['status'], 'pass')
        for subs in ([{'seq': 7}, {'seq': 8}], [{'seq': 8}]):
            row = legacy_finding('incomplete_group_result', subrules=subs)
            self.assertEqual(display_review([row], {})[0][0]['status'], 'needs_review')

    def test_summary_keeps_business_actions_and_real_risk_not_normal_reminders(self):
        rows = [
            {'finding_id': 'normal', 'status': 'pass', 'reminder': ['一般提示']},
            {'finding_id': 'na', 'status': 'not_applicable', 'reminder': ['一般提示']},
            {'finding_id': 'medium', 'rule_name': '外部核验', 'status': 'needs_review',
                'reason': '核验记录缺失', 'reminder': ['补核验记录'], 'risk_level': 'medium'},
            {'finding_id': 'high', 'rule_name': '金额核对', 'status': 'fail',
                'reason': '金额不一致', 'risk_level': 'high'},
            legacy_finding(),
        ]
        summary = build_review_summary(rows, [])['sections'][0]
        self.assertEqual([item['key'] for item in summary['items']], ['high', 'medium'])
        self.assertNotIn('一般提示', summary['message'])
        self.assertEqual(summary['status_counts']['pass'], 2)

    def test_exact_same_statement_merges_and_unrated_stays_unrated(self):
        rows = [{'finding_id': str(i), 'status': 'needs_review', 'reason': '同一具体疑点',
                 'reminder': ['同一步处理']} for i in range(2)]
        summary = build_review_summary(rows, [])['sections'][0]
        self.assertEqual(len(summary['items']), 1)
        self.assertEqual(summary['items'][0]['finding_ids'], ['0', '1'])
        self.assertIsNone(summary['items'][0]['risk_level'])

    def test_parser_diagnostics_leave_business_summary_without_hiding_business_gaps(self):
        rows = [
            {'finding_id': 'field', 'tier': 'parse_quality', 'status': 'needs_review', 'reason': '字段有工作值，缺坐标'},
            {'finding_id': 'parse', 'rule_id': 'PARSING_READY', 'status': 'needs_review', 'reason': '识别提示'},
            {'finding_id': 'holiday', 'rule_id': 'R04S02', 'status': 'needs_review', 'reason': '缺外部节假日依据'},
            {'finding_id': 'facility', 'rule_id': 'FACILITY_APPLICABILITY', 'status': 'needs_review', 'reason': '授信关联无法确认'},
        ]
        saved = deepcopy(rows)
        section = build_review_summary(rows, [])['sections'][0]
        self.assertEqual([item['key'] for item in section['items']], ['holiday', 'facility'])
        self.assertEqual(section['diagnostic_count'], 2)
        self.assertEqual(section['technical_count'], 0)
        self.assertEqual(rows, saved)

    def test_execution_failure_is_visible_as_incomplete_not_clean_review(self):
        rows = [{'finding_id': 'error', 'status': 'needs_review', 'c1_review': {'service_error': 'unavailable'}}]
        section = build_review_summary(rows, [])['sections'][0]
        self.assertEqual(section['technical_count'], 1)
        self.assertIn('尚未完成', section['message'])


if __name__ == '__main__':
    unittest.main()
