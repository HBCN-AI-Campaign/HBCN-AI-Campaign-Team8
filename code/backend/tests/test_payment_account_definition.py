"""Offline SDK/reuse seam checks; synthetic accounts, no OCR/model/DB calls."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.parsing.pipeline import (
    _field_resolution_basis, field_resolution_definitions, resolve_parse_fields,
)
from tests.test_parsing_definition_reuse import answer, refresh_functions


ACCOUNT = '735-864209-157'
PAYEE_ACCOUNT = '964200001583'
OLD_NOTE = '按字段识别（授信部分）业务映射，核对表单右侧付款账号；不得取收款人账号或同名其他账号。'


def fixture():
    definitions = field_resolution_definitions('PAYMENT_INSTRUCTION')
    document = dict(doc_code='PAY', type_code='PAYMENT_INSTRUCTION',
        source_sha256='synthetic-pi-original', pdf_file='uploads/synthetic-pi.pdf',
        ocr_text_pages=[dict(page=1, text='Amount in Words\nSynthetic words ' + ACCOUNT
                            + '\n账号 Account No./Credit Card No.\n收款人账号 ' + PAYEE_ACCOUNT)], fields=[])
    audits, values = {}, {}
    for key, definition in definitions.items():
        value = {'payee_account': PAYEE_ACCOUNT, 'amount': '7700.00', 'currency': 'EUR'}.get(key)
        source = dict(key=key, label=definition.get('label', key),
            data_type=definition['data_type'], required=definition.get('required', False),
            kind='text', value=value, effective_value=value,
            status='missing' if value is None else 'accepted',
            verification_status='missing' if value is None else 'verified',
            method='vision', issues=[], candidates=[])
        if key == 'payment_account':
            source['candidates'] = [dict(value=None, raw_value='', method='vision',
                reason='Synthetic previous reading: no value after the OCR label')]
        document['fields'].append(deepcopy(source))
        machine = {**deepcopy(source), 'method': 'sdk_field_resolution',
            'ai_resolution': answer('PAY:' + key, value),
            'value_origin': 'ai', 'ai_resolution_applied': True}
        old_definition = deepcopy(definition)
        if key == 'payment_account':
            old_definition.update(aliases=[], note=OLD_NOTE)
            old_definition.pop('semantic_revision', None)
        machine['ai_resolution_basis'] = _field_resolution_basis(document, machine, old_definition)
        audits[key] = dict(final_value=value, status=source['status'], machine=machine)
        values[key] = value
    imported = dict(run_id='synthetic-source', source_doc_code='PAY',
        source_sha256=document['source_sha256'], fields=deepcopy(audits))
    doc = SimpleNamespace(id=18, doc_code='PAY', type_code='PAYMENT_INSTRUCTION',
        pdf_file=document['pdf_file'], field_sources={}, field_verifications=[],
        fields={**values, '_parsing': imported, '_parsing_current': deepcopy(imported)})
    return SimpleNamespace(id=3, documents=[doc]), dict(documents=[document])


class PaymentAccountDefinitionTests(unittest.TestCase):
    def setUp(self):
        for name in ('socket.socket.connect', 'socket.create_connection', 'subprocess.Popen'):
            guard = patch(name, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start(); self.addCleanup(guard.stop)
        visual = patch('app.parsing.selective_visual.refresh_visual_sources', return_value={})
        visual.start(); self.addCleanup(visual.stop)
        self.functions = refresh_functions()
        self.functions['_native_source_pages'] = lambda *args: ([], [])
        self.calls = []
        self.result_value = ACCOUNT

    def runner(self, operation, payload):
        self.assertEqual(operation, 'field_resolution')
        self.calls.append(deepcopy(payload))
        return dict(items=[answer(item['id'], self.result_value)
                           for item in payload['items']], model_trace=[])

    def test_fresh_payload_carries_label_guidance_and_original_cross_column_context(self):
        task, receipt = fixture()
        for field in receipt['documents'][0]['fields']:
            field.update(deepcopy(task.documents[0].fields['_parsing']['fields'][field['key']]['machine']))
        account = next(f for f in receipt['documents'][0]['fields'] if f['key'] == 'payment_account')
        for key in ('ai_resolution', 'ai_resolution_basis', 'ai_resolution_applied'):
            account.pop(key, None)
        output = resolve_parse_fields(receipt, runner=self.runner)
        self.assertEqual([i['id'] for i in self.calls[0]['items']], ['PAY:payment_account'])
        definition = self.calls[0]['items'][0]['definition']
        self.assertIn('Account No./Credit Card No.', definition['aliases'])
        self.assertIn('账号', definition['aliases'])
        self.assertIn('右邻', definition['note'])
        self.assertIn('串栏', definition['note'])
        self.assertEqual(self.calls[0]['documents'][0]['ocr_text_pages'], receipt['documents'][0]['ocr_text_pages'])
        fields = {f['key']: f for f in output['documents'][0]['fields']}
        self.assertEqual(fields['payment_account']['candidates'], account['candidates'])
        self.assertEqual(fields['payee_account']['value'], PAYEE_ACCOUNT)

    def test_completed_old_missing_refreshes_only_account_then_reuses(self):
        task, receipt = fixture()
        before = deepcopy(task.documents[0].fields)
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['PAY:payment_account'])
        self.assertTrue(self.functions['apply_document'](task.documents[0], output['documents'][0],
            actor_id=4, resolution=output['field_resolution'], resolve_with_ai=True))
        saved = task.documents[0].fields
        self.assertEqual(saved['payment_account'], ACCOUNT)
        self.assertEqual(saved['payee_account'], before['payee_account'])
        self.assertEqual(saved['amount'], before['amount'])
        self.assertEqual(saved['_parsing'], before['_parsing'])
        self.calls.clear()
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])

    def test_unversioned_missing_refreshes_only_account(self):
        task, receipt = fixture()
        for layer in ('_parsing', '_parsing_current'):
            task.documents[0].fields[layer]['fields']['payment_account']['machine'].pop('ai_resolution_basis')
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['PAY:payment_account'])

    def test_human_account_remains_protected(self):
        task, receipt = fixture()
        task.documents[0].fields['payment_account'] = '经办人核实的账号'
        task.documents[0].fields['_field_edits'] = [{'field_key': 'payment_account'}]
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])
        field = next(f for f in output['documents'][0]['fields'] if f['key'] == 'payment_account')
        self.assertEqual(field['value'], '经办人核实的账号')
        self.assertEqual(field['value_origin'], 'human')

    def test_actual_missing_response_does_not_borrow_payee_account(self):
        task, receipt = fixture()
        receipt['documents'][0]['ocr_text_pages'][0]['text'] = (
            '账号 Account No./Credit Card No.\n收款人账号 ' + PAYEE_ACCOUNT)
        self.result_value = None
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['PAY:payment_account'])
        self.functions['apply_document'](task.documents[0], output['documents'][0],
            actor_id=4, resolution=output['field_resolution'], resolve_with_ai=True)
        self.assertIsNone(task.documents[0].fields['payment_account'])
        self.assertEqual(task.documents[0].fields['payee_account'], PAYEE_ACCOUNT)


if __name__ == '__main__':
    unittest.main()
