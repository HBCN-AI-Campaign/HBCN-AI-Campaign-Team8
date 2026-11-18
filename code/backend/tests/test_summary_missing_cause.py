"""Offline missing-cause transport and presentation boundaries; no AI calls."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from app.assistant_business import _normalize, _business_instructions
from app.business_review.c1 import C1Client, Question, decide
from app.business_review.review_summary import build_review_summary


def missing(fid, *, cause='CONTRACT-1:reverse-terms', payment=1, **extra):
    return {'finding_id': fid, 'rule_id': fid, 'rule_name': f'检查 {fid}',
            'status': 'needs_review', 'risk_level': 'medium', 'reason': f'{fid} 暂无法核对',
            'transaction_scope': {'payment_doc_id': payment},
            'c1_review': {'review_issue': 'missing_evidence', 'summary_issue_key': cause,
                          'summary_issue_reason': '缺少合同通用条款，相关检查暂无法完成。'}, **extra}


class MissingCauseTests(unittest.TestCase):
    def test_optional_cause_survives_normal_dto_and_c1_without_changing_verdict(self):
        payload = {'items': [{'id': 'R1'}]}
        answer = {'id': 'R1', 'status': 'needs_review', 'review_issue': 'missing_evidence',
                  'reason': '未能核对生效条件', 'summary_issue_key': 'CONTRACT-1:reverse-terms',
                  'summary_issue_reason': '缺少合同通用条款，相关检查暂无法完成。'}
        normalized = _normalize('rule_review', payload, {'items': [answer]}, [])
        self.assertIsNone(normalized['error'])
        with patch('app.business_review.c1.run_business_analysis', return_value=normalized):
            row = decide('{}', [Question('R1', 'condition')], C1Client())['items']['R1']
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['summary_issue_key'], answer['summary_issue_key'])
        self.assertEqual(row['summary_issue_reason'], answer['summary_issue_reason'])
        self.assertIn('never include the current rule ID', _business_instructions('rule_review'))
        # Malformed optional display data is discarded, never a new review gate.
        malformed = _normalize('rule_review', payload, {'items': [{**answer, 'summary_issue_key': {}}]}, [])
        self.assertIsNone(malformed['error'])
        self.assertIsNone(malformed['items'][0]['summary_issue_key'])

    def test_common_missing_cause_preserves_all_details_and_highest_risk(self):
        rows = [missing('effective'), missing('expiry', risk_level='high')]
        original = deepcopy(rows)
        section = build_review_summary(rows, [{'id': 1, 'type_code': 'PAYMENT_INSTRUCTION'}])['sections'][1]
        self.assertEqual(len(section['items']), 1)
        item = section['items'][0]
        self.assertEqual(item['reason'], '缺少合同通用条款，相关检查暂无法完成。')
        self.assertEqual(item['finding_ids'], ['effective', 'expiry'])
        self.assertEqual(item['affected_checks'], [
            {'finding_id': 'effective', 'name': '检查 effective'}, {'finding_id': 'expiry', 'name': '检查 expiry'}])
        self.assertEqual(item['risk_level'], 'high')
        self.assertEqual(section['status_counts'], {'needs_review': 2})
        self.assertEqual(rows, original)

    def test_other_causes_failures_hard_differences_and_payments_are_not_swallowed(self):
        rows = [missing('one'), missing('two'), missing('country', cause='PI-1:bank-country'),
                missing('list', cause='sanctions:list'), missing('amount', status='fail', risk_level='high'),
                missing('entity', hard_rule_difference=True), missing('other-payment', payment=2)]
        documents = [{'id': i, 'type_code': 'PAYMENT_INSTRUCTION'} for i in (1, 2)]
        summary = build_review_summary(rows, documents)
        self.assertEqual([i['finding_ids'] for i in summary['sections'][1]['items']],
                         [['amount'], ['one', 'two'], ['country'], ['list'], ['entity']])
        self.assertEqual(summary['sections'][2]['items'][0]['finding_ids'], ['other-payment'])
        for row in rows:
            row['dimension'] = 'E'
        compliance = build_review_summary(rows, documents)['sections'][-1]
        self.assertEqual(len(compliance['items']), 6)

    def test_legacy_similar_text_or_a_key_without_a_common_reason_is_not_guessed(self):
        rows = [missing('one'), missing('two')]
        for row in rows:
            row['c1_review'].pop('summary_issue_reason')
        items = build_review_summary(rows, [])['sections'][0]['items']
        self.assertEqual(len(items), 2)

    def test_an_independent_failed_subrule_is_not_hidden_inside_a_common_gap(self):
        rows = [missing('one'), missing('two', subrule_results=[{'seq': 2, 'status': 'fail', 'reason': '金额不一致'}])]
        self.assertEqual(len(build_review_summary(rows, [])['sections'][0]['items']), 2)


if __name__ == '__main__':
    unittest.main()
