"""Synthetic, offline production-seam checks for a lender's actual scope."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.parsing.pipeline import (
    _field_resolution_basis, field_resolution_definitions, resolve_parse_fields,
)
from tests.test_parsing_definition_reuse import answer, refresh_functions


BANK = 'Example Lending Corporation'
BORROWER = 'Example Metal Trading Ltd'
FULL_LENDER = BANK + ', acting only through its Northern Branch, excluding its agency offices'


def fixture():
    definitions = field_resolution_definitions('FACILITY_LETTER')
    receipt = dict(doc_code='FOL', type_code='FACILITY_LETTER',
        source_sha256='synthetic-lender-source', pdf_file='uploads/synthetic-fol.pdf',
        ocr_text_pages=[dict(page=1, text='Lender: ' + FULL_LENDER + '\nBorrower: ' + BORROWER)], fields=[])
    audits, values = {}, {}
    for key, definition in definitions.items():
        value = {'lender_branch': BANK, 'borrower': BORROWER, 'facility_amount': '760000'}.get(key)
        source = dict(key=key, label=definition.get('label', key),
            data_type=definition['data_type'], required=definition.get('required', False),
            kind='text', value=value, effective_value=value, status='accepted',
            verification_status='verified', method='vision', issues=[], candidates=[])
        if key == 'lender_branch':
            source['candidates'] = [dict(value=FULL_LENDER, method='vision',
                evidence=[dict(page=1, text='Lender: ' + FULL_LENDER)]),
                dict(value=BANK, method='ocr_semantic',
                evidence=[dict(page=2, text='For and on behalf of ' + BANK)])]
        receipt['fields'].append(deepcopy(source))
        machine = {**deepcopy(source), 'method': 'sdk_field_resolution',
            'ai_resolution': answer('FOL:' + key, value),
            'value_origin': 'ai', 'ai_resolution_applied': True}
        old_definition = deepcopy(definition)
        if key == 'lender_branch':
            old_definition['note'] = ''
            old_definition.pop('semantic_revision', None)
        machine['ai_resolution_basis'] = _field_resolution_basis(receipt, machine, old_definition)
        audits[key] = dict(final_value=value, status='accepted', machine=machine)
        values[key] = value
    imported = dict(run_id='synthetic-source', source_doc_code='FOL',
        source_sha256=receipt['source_sha256'], fields=deepcopy(audits))
    doc = SimpleNamespace(id=25, doc_code='FOL', type_code='FACILITY_LETTER',
        pdf_file=receipt['pdf_file'], field_sources={}, field_verifications=[],
        fields={**values, '_parsing': imported, '_parsing_current': deepcopy(imported)})
    return SimpleNamespace(id=8, documents=[doc]), dict(documents=[receipt])


class FolLenderScopeDefinitionTests(unittest.TestCase):
    def setUp(self):
        for name in ('socket.socket.connect', 'socket.create_connection', 'subprocess.Popen'):
            guard = patch(name, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start(); self.addCleanup(guard.stop)
        visual = patch('app.parsing.selective_visual.refresh_visual_sources', return_value={})
        visual.start(); self.addCleanup(visual.stop)
        self.functions = refresh_functions()
        self.functions['_native_source_pages'] = lambda *args: ([], [])
        self.calls = []
        self.result_value = FULL_LENDER

    def runner(self, operation, payload):
        self.assertEqual(operation, 'field_resolution')
        self.calls.append(deepcopy(payload))
        return dict(items=[answer(item['id'], self.result_value)
                           for item in payload['items']], model_trace=[])

    def test_fresh_definition_preserves_scope_question_and_complete_candidates(self):
        task, receipt = fixture()
        for field in receipt['documents'][0]['fields']:
            field.update(deepcopy(task.documents[0].fields['_parsing']['fields'][field['key']]['machine']))
        lender = next(f for f in receipt['documents'][0]['fields'] if f['key'] == 'lender_branch')
        for key in ('ai_resolution', 'ai_resolution_basis', 'ai_resolution_applied'):
            lender.pop(key, None)
        output = resolve_parse_fields(receipt, runner=self.runner)
        self.assertEqual([i['id'] for i in self.calls[0]['items']], ['FOL:lender_branch'])
        note = self.calls[0]['items'][0]['definition']['note']
        self.assertIn('法定主体', note)
        self.assertIn('范围', note)
        self.assertIn('例外', note)
        self.assertIn('具体经办分行', note)
        self.assertEqual(self.calls[0]['documents'][0]['ocr_text_pages'], receipt['documents'][0]['ocr_text_pages'])
        field = next(f for f in output['documents'][0]['fields'] if f['key'] == 'lender_branch')
        self.assertEqual(field['candidates'], lender['candidates'])

    def test_completed_short_value_redecides_only_lender_then_reuses(self):
        task, receipt = fixture()
        before = deepcopy(task.documents[0].fields)
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['FOL:lender_branch'])
        self.assertTrue(self.functions['apply_document'](task.documents[0], output['documents'][0],
            actor_id=6, resolution=output['field_resolution'], resolve_with_ai=True))
        self.assertEqual(task.documents[0].fields['lender_branch'], FULL_LENDER)
        self.assertEqual(task.documents[0].fields['borrower'], before['borrower'])
        self.assertEqual(task.documents[0].fields['facility_amount'], before['facility_amount'])
        self.assertEqual(task.documents[0].fields['_parsing'], before['_parsing'])
        self.calls.clear()
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])

    def test_unversioned_short_value_redecides_only_lender(self):
        task, receipt = fixture()
        for layer in ('_parsing', '_parsing_current'):
            task.documents[0].fields[layer]['fields']['lender_branch']['machine'].pop('ai_resolution_basis')
        self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['FOL:lender_branch'])

    def test_human_lender_remains_protected(self):
        task, receipt = fixture()
        task.documents[0].fields['lender_branch'] = 'Human confirmed lender'
        task.documents[0].fields['_field_edits'] = [{'field_key': 'lender_branch'}]
        output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
        self.assertEqual(self.calls, [])
        field = next(f for f in output['documents'][0]['fields'] if f['key'] == 'lender_branch')
        self.assertEqual(field['value'], 'Human confirmed lender')
        self.assertEqual(field['value_origin'], 'human')

    def test_specific_branch_no_scope_and_missing_stay_as_actual_runner_decided(self):
        for text, value in (
            ('Lender: ' + BANK + ', Southern Branch only', BANK + ', Southern Branch only'),
            ('Lender: ' + BANK, BANK),
            ('Borrower: ' + BORROWER, None),
        ):
            with self.subTest(source=text):
                task, receipt = fixture()
                receipt['documents'][0]['ocr_text_pages'] = [dict(page=1, text=text)]
                lender = next(f for f in receipt['documents'][0]['fields'] if f['key'] == 'lender_branch')
                lender.update(value=None, effective_value=None, candidates=[], raw_value=None)
                self.calls.clear()
                self.result_value = value
                output = self.functions['_resolve_cached_result'](task, receipt, 'version', runner=self.runner)
                self.assertEqual([i['id'] for p in self.calls for i in p['items']], ['FOL:lender_branch'])
                self.functions['apply_document'](task.documents[0], output['documents'][0],
                    actor_id=6, resolution=output['field_resolution'], resolve_with_ai=True)
                self.assertEqual(task.documents[0].fields['lender_branch'], value)
                self.assertEqual(task.documents[0].fields['borrower'], BORROWER)


if __name__ == '__main__':
    unittest.main()
