"""Current reminders must not resurrect pre-C1 handoffs; no AI or database."""
from copy import deepcopy
import unittest

from app.business_review.read_projection import display_current_suggestion, display_review
from .test_business_review_report_risk import finding, render, section


def reviewed(status='pass', reminder=None):
    reminders = [] if reminder is None else reminder
    return finding('R04S02', status, 'medium', '真实风险说明',
        suggestion='旧代码要求移交人工', reminder=['旧顶层提醒'],
        rule_result_before_c1={'status': 'needs_review', 'why': '原计算待联网'},
        c1_review={'stage': 'sdk', 'route': 'deepseek', 'status': status,
                   'reason': '已有适用依据的实际判断', 'reminder': reminders})


class CurrentReviewSuggestionTests(unittest.TestCase):
    def test_explicit_empty_reminder_replaces_handoff_without_mutating_audit(self):
        for status in ('pass', 'not_applicable', 'fail', 'needs_review'):
            with self.subTest(status=status):
                original = reviewed(status)
                before = deepcopy(original)
                rows, _ = display_review([original], {})
                item = rows[0]
                self.assertEqual(item['suggestion'], '')
                self.assertEqual(item['reminder'], [])
                self.assertEqual(item['rule_suggestion_before_c1'], before['suggestion'])
                self.assertEqual(item['rule_result_before_c1'], before['rule_result_before_c1'])
                for key in ('status', 'risk_level', 'risk_reason', 'requires_resolution'):
                    self.assertEqual(item[key], before[key])
                self.assertEqual(original, before)
                again, _ = display_review(rows, {})
                self.assertEqual(again, rows)

    def test_real_model_reminders_survive_even_a_pass_and_html_uses_same_projection(self):
        for status in ('pass', 'fail', 'needs_review'):
            with self.subTest(status=status):
                original = reviewed(status, ['仅核具体缺口', '<有据提醒>'])
                item = display_current_suggestion(original)
                self.assertEqual(item['reminder'], ['仅核具体缺口', '<有据提醒>'])
                self.assertEqual(item['suggestion'], '仅核具体缺口；<有据提醒>')
                html = section(render([original]), 'R04S02')
                self.assertIn('仅核具体缺口', html)
                self.assertIn('&lt;有据提醒&gt;', html)
                self.assertNotIn('旧代码要求移交人工', html)
                self.assertIn('class="risk risk-medium">中风险</span>', html)

    def test_incomplete_failed_stale_and_hard_difference_keep_existing_suggestion(self):
        cases = []
        for change in ({'service_error': 'sdk_timeout'}, {'stage': 'skipped'},
                       {'route': 'stale_input'}, {'status': 'needs_review'},
                       {'reason': ''}, {'reminder': None}, {'reminder': [1]}):
            item = reviewed()
            item['c1_review'].update(change)
            cases.append(item)
        for flag in ('pending_review', 'hard_rule_difference', 'automation_blocked',
                     'resolution_review_required'):
            item = reviewed()
            item[flag] = True
            cases.append(item)
        for key in ('reminder',):
            item = reviewed()
            del item['c1_review'][key]
            cases.append(item)
        item = reviewed()
        del item['c1_review']
        cases.append(item)
        for original in cases:
            with self.subTest(original=original):
                self.assertEqual(display_current_suggestion(original), original)
                self.assertIn('旧代码要求移交人工', section(render([original]), 'R04S02'))

    def test_html_empty_reminder_does_not_fall_back_for_historical_run(self):
        original = reviewed()
        before = deepcopy(original)
        for current in (True, False):
            html = render([original], is_current=current)
            self.assertNotIn('旧代码要求移交人工', section(html, 'R04S02'))
        self.assertEqual(original, before)


if __name__ == '__main__':
    unittest.main()
