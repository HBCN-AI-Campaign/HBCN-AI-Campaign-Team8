"""Offline production-seam coverage for keeping a facility's own qualifiers."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.parsing.pipeline import (
    _field_resolution_basis, field_resolution_definitions, resolve_parse_fields,
)
from tests.test_parsing_definition_reuse import answer, refresh_functions


def fixture():
    definitions = field_resolution_definitions('DRAWDOWN_INSTRUCTION')
    receipt = dict(doc_code='DRAW', type_code='DRAWDOWN_INSTRUCTION',
        source_sha256='bound-original', pdf_file='uploads/bound.pdf', fields=[])
    audits, values = {}, {}
    for key, definition in definitions.items():
        value = {'facility': '贸易融资', 'amount': '125000.00', 'currency': 'EUR'}.get(key)
        source = dict(key=key, label=definition.get('label', key),
            data_type=definition['data_type'], required=definition.get('required', False),
            kind='text', value=value, effective_value=value, status='accepted',
            verification_status='verified', method='vision', issues=[], candidates=[])
        if key == 'facility':
            source['candidates'] = [dict(value='贸易融资，最高EUR2500000',
                evidence=dict(page=1, text='贸易融资，最高EUR2500000'))]
        receipt['fields'].append(deepcopy(source))
        machine = {**deepcopy(source), 'method': 'sdk_field_resolution',
            'ai_resolution': answer('DRAW:' + key, value),
            'value_origin': 'ai', 'ai_resolution_applied': True}
        old_definition = deepcopy(definition)
        if key == 'facility':
            # A completed decision under the production definition before this
            # fix; the old receipt's candidates already contain the qualifier.
            old_definition['note'] = ''
            old_definition.pop('semantic_revision', None)
        machine['ai_resolution_basis'] = _field_resolution_basis(receipt, machine, old_definition)
        audits[key] = dict(final_value=value, status='accepted', machine=machine)
        values[key] = value
    imported = dict(run_id='offline-source', source_doc_code='DRAW',
        source_sha256='bound-original', fields=deepcopy(audits))
    doc = SimpleNamespace(id=9, doc_code='DRAW', type_code='DRAWDOWN_INSTRUCTION',
        pdf_file=receipt['pdf_file'], field_sources={}, field_verifications=[],
        fields={**values, '_parsing': imported, '_parsing_current': deepcopy(imported)})
    return SimpleNamespace(id=1, documents=[doc]), dict(documents=[receipt])


class DrawdownFacilityLimitDefinitionTests(unittest.TestCase):
    def setUp(self):
        for name in ('socket.socket.connect', 'socket.create_connection', 'subprocess.Popen'):
            guard = patch(name, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start(); self.addCleanup(guard.stop)
        visual = patch('app.parsing.selective_visual.refresh_visual_sources', return_value={})
        visual.start(); self.addCleanup(visual.stop)
        self.functions = refresh_functions()
        self.functions['_native_source_pages'] = lambda *args: ([], [])
        self.calls = []

    def runner(self, operation, payload):
        self.assertEqual(operation, 'field_resolution')
        self.calls.append(deepcopy(payload))
        return dict(items=[answer(item['id'], '贸易融资，最高EUR2500000')
                           for item in payload['items']], model_trace=[])

    def test_fresh_sdk_receives_qualifier_definition_and_keeps_drawdown_amount(self):
        task, receipt = fixture()
        document = receipt['documents'][0]
        for field in document['fields']:
            saved = deepcopy(task.documents[0].fields['_parsing']['fields'][field['key']]['machine'])
            field.update(saved)
        facility = next(f for f in document['fields'] if f['key'] == 'facility')
        for key in ('ai_resolution', 'ai_resolution_basis', 'ai_resolution_applied'):
            facility.pop(key, None)
        result = resolve_parse_fields(receipt, runner=self.runner)
        self.assertEqual([i['id'] for i in self.calls[0]['items']], ['DRAW:facility'])
        definition = self.calls[0]['items'][0]['definition']
        self.assertIn('额度上限', definition['note'])
        self.assertIn('提款金额', definition['note'])
        fields = {f['key']: f for f in result['documents'][0]['fields']}
        self.assertEqual(fields['amount']['value'], '125000.00')
        self.assertEqual(fields['facility']['candidates'], facility['candidates'])

    def test_existing_completed_facility_redecides_only_it_then_reuses(self):
        task, receipt = fixture()
        before = deepcopy(task.documents[0].fields)
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['DRAW:facility'])
        self.assertTrue(self.functions['apply_document'](task.documents[0], output['documents'][0],
            actor_id=3, resolution=output['field_resolution'], resolve_with_ai=True))
        fields = task.documents[0].fields
        self.assertEqual(fields['facility'], '贸易融资，最高EUR2500000')
        self.assertEqual(fields['amount'], before['amount'])
        self.assertEqual(fields['_parsing'], before['_parsing'])
        self.calls.clear()
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])

    def test_unversioned_legacy_completion_also_refreshes_only_facility(self):
        task, receipt = fixture()
        for layer in ('_parsing', '_parsing_current'):
            task.documents[0].fields[layer]['fields']['facility']['machine'].pop('ai_resolution_basis')
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['DRAW:facility'])

    def test_human_facility_stays_protected_without_other_field_calls(self):
        task, receipt = fixture()
        task.documents[0].fields['facility'] = '经办人核实的原件授信说明'
        task.documents[0].fields['_field_edits'] = [{'field_key': 'facility'}]
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])
        facility = next(f for f in output['documents'][0]['fields'] if f['key'] == 'facility')
        self.assertEqual(facility['value'], task.documents[0].fields['facility'])
        self.assertEqual(facility['value_origin'], 'human')


if __name__ == '__main__':
    unittest.main()
