import json
import unittest

from app.assistant_evidence import prepare_evidence
from app.assistant_service import _safe_final_answer, search_evidence
from app.assistant_execution import _safe_final_answer as execution_final_answer


class AssistantCoreBlockerTests(unittest.TestCase):
    def test_many_rules_do_not_starve_existing_document_fields(self):
        context = {
            'task': {'task_code': 'synthetic'},
            'results': [{'rule_id': f'R{i}', 'status': 'warn'} for i in range(24)],
            'documents': [{'doc_code': f'D{i}', 'fields': {'amount': i + 1}}
                          for i in range(7)],
        }
        hits = search_evidence(context, '请解释这笔业务的材料和问题')
        payload = prepare_evidence(hits, [])
        self.assertEqual(len(payload), 8)
        self.assertEqual({row['type'] for row in payload}, {'task', 'document', 'rule'})
        self.assertEqual(sum(row['type'] == 'document' for row in payload), 4)
        self.assertEqual(json.loads(payload[1]['text']), {'amount': 1})

    def test_matching_document_is_selected_before_unmatched_documents(self):
        context = {
            'documents': [{'doc_code': f'D{i}', 'fields': {'name': 'ordinary'}}
                          for i in range(9)] + [
                              {'doc_code': 'invoice', 'fields': {'name': 'invoice'}}],
            'results': [{'rule_id': f'R{i}'} for i in range(9)],
        }
        hits = search_evidence(context, 'invoice')
        self.assertEqual(hits[0]['id'], 'invoice')
        self.assertTrue(any(row['type'] == 'rule' for row in hits))

    def test_legal_operation_and_insufficient_evidence_answers_survive(self):
        for answer in ('请先调用解析接口，再核对已识别字段。',
                       '目前没有具体单据审核证据，请补充合同后再判断。',
                       '说明中写着“证据不足时明确说”，本笔仍需核对。',
                       '最终答案是：材料仍需补充。'):
            with self.subTest(answer=answer):
                for validator in (_safe_final_answer, execution_final_answer):
                    self.assertEqual(validator(answer), answer)

    def test_internal_planning_is_still_rejected(self):
        for answer in ('我们需要回答用户：先检索一下。最终答案是 OK。',
                       '先调用 search_knowledge_base，再组织回答。',
                       'Analysis: inspect the context first.',
                       'Reasoning:\nWe should examine the task.'):
            with self.subTest(answer=answer):
                self.assertIsNone(_safe_final_answer(answer))


if __name__ == '__main__':
    unittest.main()
