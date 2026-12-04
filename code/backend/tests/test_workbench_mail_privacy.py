import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.workbench_mail_service import prepare_mail_snapshot, initial_mail
from app.workbench_mail_patch import update_mail


class WorkbenchMailPrivacyTests(unittest.TestCase):
    def task(self, enabled=True, rule_set='guarantee_personal'):
        return SimpleNamespace(id=37, task_code='MAIL-PRIVATE', borrower='陈晓青', documents=[],
            association_data={'_review_config': {'rule_set_id': rule_set, 'privacy_enabled': enabled}})

    def test_initial_and_saved_snapshot_attach_current_private_context_without_changing_mail(self):
        task = self.task()
        with patch('app.workbench_mail_service.state_and_version', return_value=(None, None)):
            draft = prepare_mail_snapshot(None, task)
        self.assertIn('担保材料', draft['body'])
        self.assertEqual(draft['_review_context']['task_id'], 37)
        self.assertTrue(draft['_review_context']['privacy_enabled'])
        self.assertIn('陈晓青', draft['_review_context']['identity_fields']['names'])
        saved = SimpleNamespace(id=3, recipient='kept', subject='old', body='Existing 陈晓青 text',
            language='en', source_findings=[], review_run_id=4, input_hash='same', findings_hash='same')
        with patch('app.workbench_mail_service.state_and_version', return_value=(None, saved)):
            current = prepare_mail_snapshot(None, task)
        self.assertEqual(current['body'], saved.body)
        self.assertEqual(current['input_hash'], 'same')
        self.assertEqual(current['_review_context']['task_id'], 37)
        self.assertNotIn('担保材料', current['body'])
        self.assertIn('提款材料', initial_mail(self.task(rule_set='disbursement'))['body'])

    def test_mail_model_payload_masks_known_identity_and_restores_patch(self):
        task = self.task()
        with patch('app.workbench_mail_service.state_and_version', return_value=(None, None)):
            base = prepare_mail_snapshot(None, task)
        captures = []
        async def handler(request):
            if request.url.path == '/readyz':
                return httpx.Response(200, json={'status':'ready','configured':True,'assistant_protocol':2})
            body = json.loads(request.content)
            captures.append(body)
            alias = body['privacy']['values']['陈晓青']
            row = {'id':'workbench_mail_patch','value': {'patch':[
                {'op':'replace','path':'/paragraphs/0','value':alias+'已更新\n\n'}],
                'changes_summary':'局部更新'}, 'reason':'仅同步当前结论',
                'verification_status':'needs_review','evidence_refs':[]}
            return httpx.Response(200, text='data: '+json.dumps({'event':'assistant_result',
                'structured':{'items':[row]}})+'\n\n')
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with tempfile.TemporaryDirectory() as folder, \
             patch('app.config.UPLOAD_DIR', Path(folder)), \
             patch('app.assistant_business.settings.ASSISTANT_RUNTIME_URL','http://runtime'), \
             patch('app.assistant_business.settings.ASSISTANT_RUNTIME_TOKEN','unused'), \
             patch('app.assistant_business.httpx.AsyncClient',return_value=client):
            result = update_mail(base, [{'reason':'陈晓青需要核对'}], {'changed':[]})
        self.assertEqual(result['status'], 'ready', result)
        payload = captures[0]['business_payload']
        self.assertTrue(payload['privacy_enabled'])
        self.assertEqual(payload['task_id'], 37)
        self.assertNotIn('陈晓青', json.dumps(payload, ensure_ascii=False))
        self.assertIn('⟦', json.dumps(payload, ensure_ascii=False))
        self.assertIn('陈晓青已更新', result['content']['body'])
        self.assertNotIn('⟦', result['content']['body'])

    def test_disabled_mail_context_preserves_plain_payload(self):
        with patch('app.workbench_mail_service.state_and_version', return_value=(None, None)):
            base = prepare_mail_snapshot(None, self.task(enabled=False))
        response = {'items':[{'id':'workbench_mail_patch','value':{'patch':[], 'changes_summary':'不变'}}]}
        with patch('app.workbench_mail_patch.run_business_analysis',return_value=response) as call:
            result = update_mail(base, [], {})
        payload = call.call_args.args[1]
        self.assertFalse(payload['privacy_enabled'])
        self.assertEqual(payload['task_id'], 37)
        self.assertNotIn('identity_fields', payload)
        self.assertIn('陈晓青', json.dumps(payload, ensure_ascii=False))
        self.assertEqual(result['content']['body'], base['body'])


if __name__ == '__main__':
    unittest.main()
