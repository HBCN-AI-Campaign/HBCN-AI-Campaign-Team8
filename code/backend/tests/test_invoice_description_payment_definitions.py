"""Synthetic production-seam checks; no model, OCR, DB or business writes."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.parsing.pipeline import (
    _field_resolution_basis, field_resolution_definitions, resolve_parse_fields,
)
from app.parsing.registry import ITEMS
from tests.test_parsing_definition_reuse import answer, refresh_functions


OLD_ITEMS_NOTE = '逐行保留description/quantity/unit/unit_price/amount/currency/tax_basis；不能把页脚合计并入商品行。每行附block_ids。'
OLD_ROW = dict(description='SYNTHETIC COIL', quantity='14', unit='MT',
               unit_price='300', amount='4200', currency='EUR', block_ids=['p1b1'])
FULL_ROW = {**OLD_ROW, 'description': 'SYNTHETIC COIL; SPEC G42; SIZE(MM) 1.6X1234XC'}
TARGETS = ['line_items', 'payment_terms']


def fixture():
    definitions = field_resolution_definitions('PROFORMA_INVOICE')
    receipt = dict(doc_code='INV', type_code='PROFORMA_INVOICE',
        source_sha256='synthetic-invoice-source', pdf_file='uploads/synthetic-invoice.pdf',
        ocr_text_pages=[dict(page=1, text='SYNTHETIC COIL\nSPEC G42 | SIZE(MM) 1.6X1234XC\nCIF Example Port')], fields=[])
    audits, values = {}, {}
    for key, definition in definitions.items():
        value = {'line_items': [OLD_ROW], 'payment_terms': 'CIF Example Port',
                 'amount': '4200', 'currency': 'EUR'}.get(key)
        source = dict(key=key, label=definition.get('label', key),
            data_type=definition['data_type'], required=definition.get('required', False),
            kind='json' if key == 'line_items' else 'text', value=deepcopy(value),
            effective_value=deepcopy(value), status='accepted', verification_status='verified',
            method='vision', issues=[], candidates=[])
        if key == 'line_items':
            source['candidates'] = [dict(value=[{**OLD_ROW, 'spec': 'G42', 'size': '1.6X1234XC'}],
                method='ocr_semantic', evidence=[dict(page=1, text='SPEC G42 | SIZE(MM) 1.6X1234XC')])]
        elif key == 'payment_terms':
            source['candidates'] = [dict(value='CIF Example Port', method='vision',
                evidence=[dict(page=1, text='CIF Example Port')])]
        receipt['fields'].append(deepcopy(source))
        machine = {**deepcopy(source), 'method': 'sdk_field_resolution',
            'ai_resolution': answer('INV:' + key, value),
            'value_origin': 'ai', 'ai_resolution_applied': True}
        old_definition = deepcopy(definition)
        if key in TARGETS:
            old_definition['note'] = OLD_ITEMS_NOTE if key == 'line_items' else ''
            old_definition.pop('semantic_revision', None)
        machine['ai_resolution_basis'] = _field_resolution_basis(receipt, machine, old_definition)
        audits[key] = dict(final_value=deepcopy(value), status='accepted', machine=machine)
        values[key] = deepcopy(value)
    imported = dict(run_id='synthetic-source', source_doc_code='INV',
        source_sha256=receipt['source_sha256'], fields=deepcopy(audits))
    doc = SimpleNamespace(id=27, doc_code='INV', type_code='PROFORMA_INVOICE',
        pdf_file=receipt['pdf_file'], field_sources={}, field_verifications=[],
        fields={**values, '_parsing': imported, '_parsing_current': deepcopy(imported)})
    return SimpleNamespace(id=11, documents=[doc]), dict(documents=[receipt])


class InvoiceDescriptionPaymentDefinitionsTests(unittest.TestCase):
    def setUp(self):
        for name in ('socket.socket.connect', 'socket.create_connection', 'subprocess.Popen'):
            guard = patch(name, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start(); self.addCleanup(guard.stop)
        visual = patch('app.parsing.selective_visual.refresh_visual_sources', return_value={})
        visual.start(); self.addCleanup(visual.stop)
        self.functions = refresh_functions()
        self.functions['_native_source_pages'] = lambda *args: ([], [])
        self.calls = []
        self.responses = dict(line_items=[FULL_ROW], payment_terms=None)

    def runner(self, operation, payload):
        self.assertEqual(operation, 'field_resolution')
        self.calls.append(deepcopy(payload))
        return dict(items=[answer(item['id'], self.responses[item['definition']['key']])
                           for item in payload['items']], model_trace=[])

    def target_ids(self):
        return [i['id'] for p in self.calls for i in p['items']]

    def test_fresh_payload_has_both_role_definitions_and_complete_source(self):
        task, receipt = fixture()
        for field in receipt['documents'][0]['fields']:
            field.update(deepcopy(task.documents[0].fields['_parsing']['fields'][field['key']]['machine']))
            if field['key'] in TARGETS:
                for key in ('ai_resolution', 'ai_resolution_basis', 'ai_resolution_applied'):
                    field.pop(key, None)
        output = resolve_parse_fields(receipt, runner=self.runner)
        self.assertEqual(self.target_ids(), ['INV:line_items', 'INV:payment_terms'])
        definitions = {i['definition']['key']: i['definition'] for i in self.calls[0]['items']}
        self.assertIn('尺寸', definitions['line_items']['note'])
        self.assertIn('description', definitions['line_items']['note'])
        self.assertIn('贸易术语', definitions['payment_terms']['note'])
        self.assertIn('账期', definitions['payment_terms']['note'])
        self.assertEqual(self.calls[0]['documents'][0]['ocr_text_pages'], receipt['documents'][0]['ocr_text_pages'])
        for field in output['documents'][0]['fields']:
            if field['key'] in TARGETS:
                original = next(f for f in receipt['documents'][0]['fields'] if f['key'] == field['key'])
                self.assertEqual(field['candidates'], original['candidates'])

    def test_only_two_old_decisions_refresh_apply_then_reuse(self):
        task, receipt = fixture()
        before = deepcopy(task.documents[0].fields)
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.target_ids(), ['INV:line_items', 'INV:payment_terms'])
        self.assertTrue(self.functions['apply_document'](task.documents[0], output['documents'][0],
            actor_id=8, resolution=output['field_resolution'], resolve_with_ai=True))
        saved = task.documents[0].fields
        self.assertEqual(saved['line_items'], [FULL_ROW])
        self.assertIsNone(saved['payment_terms'])
        self.assertEqual(saved['amount'], before['amount'])
        self.assertEqual(saved['_parsing'], before['_parsing'])
        self.calls.clear()
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])

    def test_unversioned_old_decisions_refresh_only_two_targets(self):
        task, receipt = fixture()
        for layer in ('_parsing', '_parsing_current'):
            for key in TARGETS:
                task.documents[0].fields[layer]['fields'][key]['machine'].pop('ai_resolution_basis')
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.target_ids(), ['INV:line_items', 'INV:payment_terms'])

    def test_human_values_remain_protected(self):
        task, receipt = fixture()
        values = dict(line_items=[{**OLD_ROW, 'description': 'Human checked goods'}],
                      payment_terms='T/T 20 days after invoice')
        task.documents[0].fields.update(deepcopy(values))
        task.documents[0].fields['_field_edits'] = [dict(field_key=k) for k in TARGETS]
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])
        for field in output['documents'][0]['fields']:
            if field['key'] in TARGETS:
                self.assertEqual(field['value'], values[field['key']])
                self.assertEqual(field['value_origin'], 'human')

    def test_isolated_actual_rows_and_payment_decisions_are_not_rewritten(self):
        for rows, terms in (
            ([OLD_ROW], None),
            ([FULL_ROW, {**FULL_ROW, 'description': 'SECOND PRODUCT; SIZE 2X500 MM'}], 'O/A 45 days after B/L date'),
            ([OLD_ROW], 'T/T 15 days after shipment'),
            ([FULL_ROW], 'CIF Example Port; payment T/T 30 days after invoice'),
        ):
            with self.subTest(terms=terms):
                task, receipt = fixture()
                self.responses = dict(line_items=deepcopy(rows), payment_terms=terms)
                self.calls.clear()
                output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
                self.assertEqual(self.target_ids(), ['INV:line_items', 'INV:payment_terms'])
                self.functions['apply_document'](task.documents[0], output['documents'][0],
                    actor_id=8, resolution=output['field_resolution'], resolve_with_ai=True)
                self.assertEqual(task.documents[0].fields['line_items'], rows)
                self.assertEqual(task.documents[0].fields['payment_terms'], terms)

    def test_shared_items_and_other_document_terms_unchanged(self):
        self.assertEqual(ITEMS['note'], OLD_ITEMS_NOTE)
        contract = field_resolution_definitions('COMMERCIAL_CONTRACT')
        self.assertEqual(contract['line_items']['note'], OLD_ITEMS_NOTE)
        self.assertEqual(contract['payment_terms']['note'], '')
        self.assertNotIn('semantic_revision', contract['line_items'])
        self.assertNotIn('semantic_revision', contract['payment_terms'])


if __name__ == '__main__':
    unittest.main()
