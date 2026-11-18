"""Offline check of the existing skill entry and current-case context transport."""
import unittest
from types import SimpleNamespace
from urllib.parse import urlparse
from unittest.mock import patch

from tests import test_assistant_api as fixture


class ReviewIssueListSkillTests(unittest.TestCase):
    setUp = fixture.AssistantApiTests.setUp
    tearDown = fixture.AssistantApiTests.tearDown

    def test_selected_skill_receives_saved_current_review_without_running_review(self):
        prefix = '/api/assistant/v1'
        catalog = self.client.get(prefix + '/skill-library', headers=self.reviewer_headers)
        self.assertEqual(catalog.status_code, 200)
        item = next(row for row in catalog.json() if row['id'] == 'review-issue-list')
        self.assertEqual(item['name'], '简洁问题清单')
        room = self.client.post(prefix + '/sessions', headers=self.reviewer_headers,
                                json={'task_code': 'REVIEWER-ONLY'}).json()
        seen = []
        read_receipts = []

        async def fake_agent(message, context, instructions):
            seen.append((context, instructions))
            workspace = context['workspace']
            for section in ('directory', 'task', 'results'):
                receipt = self.client.post(urlparse(workspace['url']).path,
                    headers={'Authorization': 'Bearer ' + workspace['token']},
                    json={'action': 'read_business', 'section': section})
                self.assertEqual(receipt.status_code, 200, receipt.text)
                read_receipts.append(receipt.json())
            yield {'event': 'assistant_result', 'answer': '测试传递回执', 'citations': []}

        snapshot = {'run_id': 42, 'is_current': True, 'status': 'completed', 'findings': [
            {'finding_id': 'finding-a', 'rule_id': 'rule-a', 'rule_name': '独立检查',
             'reason': '需核实合同条款', 'risk_level': 'medium',
             'evidence': [{'doc_id': 7, 'page': 2}], 'related_fields': [{'doc_id': 7, 'field_key': 'purpose'}]},
        ]}
        with patch('app.business_review.service.latest_review_run', return_value=SimpleNamespace(id=42)), \
             patch('app.business_review.service.run_response', return_value=snapshot), \
             patch('app.business_review.service.evaluate_review', side_effect=AssertionError('must not re-review')), \
             patch('app.assistant_service.run_agent_events', fake_agent):
            response = self.client.post(prefix + f"/sessions/{room['id']}/messages/stream",
                                        headers=self.reviewer_headers, json={
                                            'content': '整理当前任务的简洁问题清单',
                                            'skill_id': 'review-issue-list',
                                            'client_message_id': 'issue-list-offline-0001',
                                        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(seen), 1)
        context, instructions = seen[0]
        self.assertEqual(context['task']['task_code'], 'REVIEWER-ONLY')
        self.assertEqual(context['workspace']['task_code'], 'REVIEWER-ONLY')
        self.assertEqual(len(read_receipts), 3)
        self.assertEqual(read_receipts[-1]['run_id'], 42)
        self.assertTrue(read_receipts[-1]['is_current'])
        self.assertIn('finding-a', str(read_receipts[-1]))
        self.assertIn('rule-a', str(read_receipts[-1]))
        self.assertIn('page', str(read_receipts[-1]))
        self.assertIn('action=read_business', instructions)
        self.assertIn('不同支付分别列出', instructions)
        self.assertIn('不启动识别、重审', instructions)
        self.assertIn('不改变审批、审核或任务状态', instructions)


if __name__ == '__main__':
    unittest.main()
