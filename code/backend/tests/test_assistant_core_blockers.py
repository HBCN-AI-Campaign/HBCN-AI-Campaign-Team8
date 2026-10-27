import json
import asyncio
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.assistant_evidence import prepare_evidence
from app.assistant_service import _rag_search, _safe_final_answer, search_evidence, task_context
from app.assistant_execution import _safe_final_answer as execution_final_answer
from app.assistant_readiness import rag_readiness


class AssistantCoreBlockerTests(unittest.TestCase):
    def test_current_review_outcome_and_resolution_replace_legacy_rule_projection(self):
        task = SimpleNamespace(id=1, task_code='SYNTHETIC', borrower='Test', drawdown_currency='USD',
                               drawdown_amount=Decimal('1'), status='pending', documents=[],
                               results=[SimpleNamespace(rule_id='R1', rule_name='Old', status='fail',
                                                        why='old', suggestion='old')])
        snapshot = {'run_id': 20, 'is_current': True, 'status': 'needs_review',
                    'decision_model': {'status': 'completed', 'skipped': [
                        {'rule_id': 'R1', 'code': 'synthetic', 'reason': 'independent branch skipped'}]},
                    'findings': [{'finding_id': 'R1', 'rule_id': 'R1', 'status': 'pass',
                                  'why': 'semantic check completed', 'resolution': {'action': 'acknowledge', 'reason': ''},
                                  'c1': {'items': {'R1': {'value': True, 'reason': 'consistent', 'stage': 'model'}}}}],
                    'advisories': {'R1': {'status': 'available', 'answer': 'Check the original.'}}}
        with patch('app.business_review.service.latest_review_run', return_value=object()), patch(
                'app.business_review.service.run_response', return_value=snapshot):
            context = task_context(task, object())
        result = context['results'][0]
        self.assertEqual(result['status'], 'pass')
        self.assertTrue(result['c1']['value'])
        self.assertEqual(result['resolution']['reason'], '')
        self.assertEqual(result['advisory']['answer'], 'Check the original.')
        self.assertEqual(result['c1_skipped'][0]['code'], 'synthetic')
        self.assertEqual(context['task']['business_review']['decision_model_status'], 'completed')
        payload = prepare_evidence(search_evidence(context, '这笔业务如何'), [])
        self.assertIn('semantic check completed', payload[1]['text'])

        for status in ('stale', 'not_run'):
            with self.subTest(status=status), patch('app.business_review.service.latest_review_run', return_value=None), patch(
                    'app.business_review.service.run_response', return_value={**snapshot, 'is_current': False,
                                                                           'status': status}):
                context = task_context(task, object())
            self.assertEqual(context['results'], [])
            self.assertEqual(context['task']['business_review']['status'], status)
            self.assertNotIn('decision_model_status', context['task']['business_review'])

    def test_failed_readiness_is_not_overridden_by_configured_capabilities(self):
        paths = []
        def handler(request):
            paths.append(request.url.path)
            return httpx.Response(503, json={'status': 'unavailable'},
                                  headers={'X-RAG-Contract-Version': '1.3.3'})
        async def probe():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await rag_readiness(client, 'http://offline', 'offline-token')
        self.assertFalse(asyncio.run(probe())['ready'])
        self.assertEqual(paths, ['/api/v1/ready'])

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

    def test_pending_ocr_and_incomplete_coverage_reach_the_model_payload(self):
        retrieval = {'evidence_status': 'insufficient', 'warnings': ['upstream warning'],
                     'evidence': [{'document_id': '1', 'chunk_id': '2', 'document_name': 'policy.pdf',
                                   'content': '用途须一致', 'metadata': {'quality_status': 'quality_review'}}]}
        with patch('app.assistant_service.settings.RAG_BASE_URL', 'http://offline'), patch(
                'app.assistant_service.query_business_knowledge', return_value=retrieval):
            payload = prepare_evidence(_rag_search({}, '用途'), [])
        self.assertEqual(payload[0]['id'], '2')
        self.assertIn('用途须一致', payload[0]['text'])
        self.assertIn('尚未与原件核实', payload[0]['text'])
        self.assertIn('检索覆盖未完整核实', payload[0]['text'])
        self.assertNotIn('upstream warning', payload[0]['text'])


if __name__ == '__main__':
    unittest.main()
