"""Production function replay in memory; no DB, SDK, OCR, C1 or service.

The business functions are compiled unchanged from their source AST to avoid
importing their ORM dependencies. Responses are synthetic technical contracts.
"""
import ast
from contextlib import nullcontext
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.parsing.current import current_parsing
from app.parsing.pipeline import (field_resolution_definitions, has_field_resolution,
    resolve_parse_fields)
from app.parsing.rule_fields import project_rule_fields


APP = Path(__file__).resolve().parents[1] / 'app'


def production_functions(path, names, namespace):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    nodes = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in names]
    assert {node.name for node in nodes} == set(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)
    return namespace


def refresh_functions():
    namespace = dict(__package__='app.business_review', deepcopy=deepcopy,
        current_parsing=current_parsing, project_rule_fields=project_rule_fields,
        hashlib=hashlib, json=json, _VALID={'confirmed', 'absent_in_source', 'masked_in_source'},
        _BINDINGS_KEY='_field_verification_bindings')
    production_functions(APP / 'business_review/verifications.py',
        ('_binding', '_loaded_records', 'effective_statuses'), namespace)
    return production_functions(APP / 'business_review/parsing_refresh.py',
        ('_protected_keys', '_native_source_pages', '_resolve_cached_result', '_resolution_failures',
         '_document_resolution', 'apply_document'), namespace)


def answer(identity, value):
    return dict(id=identity, value=deepcopy(value), value_origin='ai',
        verification_status='needs_review' if value is not None else 'missing', confidence=None,
        reason='new source-based decision', reminder=[], evidence_refs=[])


def retain_other_field_decisions(task, receipt):
    # This fixture tests obsolete borrowers/facility_terms decisions. Other
    # revised definitions already have a decision for their current basis.
    from app.parsing.pipeline import _field_resolution_basis
    definitions = field_resolution_definitions('FACILITY_LETTER')
    for layer in ('_parsing', '_parsing_current'):
        for key, audit in task.documents[0].fields[layer]['fields'].items():
            if key not in {'borrowers', 'facility_terms'} and definitions[key].get('semantic_revision'):
                audit['machine']['ai_resolution_basis'] = _field_resolution_basis(
                    receipt['documents'][0], audit['machine'], definitions[key])


def fixture():
    definitions = field_resolution_definitions('FACILITY_LETTER')
    receipt_fields = []
    audit = {}
    values = {}
    for key in definitions:
        source = dict(key=key, label=definitions[key].get('label', key), required=False,
            data_type=definitions[key]['data_type'], kind='json', value=None,
            effective_value=None, suggested_value=None, status='needs_review',
            verification_status='needs_review', method='vision_records', candidates=[], issues=[], source=None)
        if key in ('borrowers', 'facility_terms'):
            source['row_results'] = [dict(value={'source_column': key},
                original={'source_column': key}, cells={'source_column': {
                    'raw_value': 'original source ' + key, 'sources': [
                        dict(block_id=key, page=1, text='original source ' + key,
                             bbox=[.1, .1, .5, .2], method='textin_sdk')]}})]
        old = [{'old_sdk_answer': key}] if key in ('borrowers', 'facility_terms') else None
        decision = answer('FOL:' + key, old)
        decision['reason'] = 'OLD_SDK_REASON_' + key
        machine = {**deepcopy(source), 'value': deepcopy(old), 'effective_value': deepcopy(old),
            'value_origin': 'ai', 'ai_resolution_applied': True, 'ai_resolution': decision,
            'method': 'sdk_field_resolution', 'reason': decision['reason'], 'evidence_refs': [],
            'status': 'accepted' if old else 'needs_review'}
        values[key] = deepcopy(old)
        audit[key] = dict(status='accepted', final_value=deepcopy(old), machine=machine)
        receipt_fields.append(source)
    imported = dict(run_id='offline-run', source_doc_code='FOL', source_sha256='original-sha',
        schema_version='original-schema', fields=deepcopy(audit))
    document = SimpleNamespace(id=1, doc_code='FOL', type_code='FACILITY_LETTER',
        pdf_file='uploads/original.pdf', field_sources={}, field_verifications=[],
        fields={**values, '_parsing': imported, '_parsing_current': deepcopy(imported)})
    receipt = {'documents': [dict(doc_code='FOL', type_code='FACILITY_LETTER',
        source_sha256='original-sha', pdf_file=document.pdf_file, fields=receipt_fields)]}
    task = SimpleNamespace(id=7, documents=[document])
    retain_other_field_decisions(task, receipt)
    return task, receipt


class DefinitionReuseTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.create_connection', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start(); self.addCleanup(guard.stop)
        self.functions = refresh_functions()
        visual = patch('app.parsing.selective_visual.refresh_visual_sources', return_value={})
        visual.start(); self.addCleanup(visual.stop)
        # These legacy receipt/decision fixtures have no original PDF. The
        # native-source tests below exercise the real helper and file binding.
        self.functions['_native_source_pages'] = lambda *args: ([], [])
        self.resolve = self.functions['_resolve_cached_result']
        self.apply = self.functions['apply_document']

    def execute(self, task, receipt, responses=None, runner=None):
        captured = []
        def run(operation, payload):
            self.assertEqual(operation, 'field_resolution')
            captured.append(deepcopy(payload))
            if runner:
                return runner(payload)
            return {'items': [answer(item['id'], (responses or {}).get(item['definition']['key']))
                             for item in payload['items']], 'model_trace': []}
        result = self.resolve(task, receipt, 'current-task-version', runner=run)
        return result, captured

    def apply_result(self, task, result):
        return self.apply(task.documents[0], result['documents'][0], actor_id=5,
            resolution=result['field_resolution'], resolve_with_ai=True)

    def test_only_two_revised_legacy_fields_retry_then_reuse_after_application(self):
        task, receipt = fixture()
        original_task, original_receipt = deepcopy(task), deepcopy(receipt)
        result, calls = self.execute(task, receipt, {'borrowers': [{'name': 'New source name'}],
            'facility_terms': [{'facility_name': 'Loan', 'clause_heading': 'Purpose', 'clause_text': 'Original text'}]})
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:borrowers', 'FOL:facility_terms'])
        sent = json.dumps(calls, ensure_ascii=False)
        self.assertNotIn('OLD_SDK_REASON_', sent)
        self.assertNotIn('old_sdk_answer', sent)
        self.assertTrue(all(i['current_value'] is None for i in calls[0]['items']))
        for source, output in zip(receipt['documents'][0]['fields'], result['documents'][0]['fields']):
            self.assertEqual(output['candidates'], source['candidates'])
            if 'row_results' in source:
                self.assertEqual(output['row_results'], source['row_results'])
        self.assertEqual(task, original_task); self.assertEqual(receipt, original_receipt)
        self.assertTrue(self.apply_result(task, result))
        self.assertEqual(task.documents[0].fields['_parsing'], original_task.documents[0].fields['_parsing'])
        for key in ('borrowers', 'facility_terms'):
            machine = task.documents[0].fields['_parsing_current']['fields'][key]['machine']
            self.assertEqual(set(machine['ai_resolution_basis']), {'definition_sha256', 'input_sha256', 'source_sha256'})
            self.assertEqual(len(machine['ai_resolution_history']), 1)
            self.assertIn('old_sdk_answer', json.dumps(machine['ai_resolution_history']))
        again, repeated = self.execute(task, receipt)
        self.assertEqual(repeated, [])
        self.assertEqual(again['field_resolution']['attempted_ids'], [])
        self.assertFalse(self.apply_result(task, again))

    def test_changed_definition_only_redecides_that_field_including_previous_null(self):
        task, receipt = fixture()
        result, _ = self.execute(task, receipt)
        self.apply_result(task, result)
        old = field_resolution_definitions('FACILITY_LETTER')
        revised = deepcopy(old)
        revised['borrowers']['note'] += ' New source interpretation question.'
        with patch('app.parsing.pipeline.field_resolution_definitions', return_value=revised):
            _, calls = self.execute(task, receipt, {'borrowers': [{'name': 'New'}]})
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:borrowers'])
        self.assertIsNone(task.documents[0].fields['facility_terms'])

    def test_changed_source_retries_one_field_without_rewriting_source_receipt(self):
        task, receipt = fixture()
        result, _ = self.execute(task, receipt)
        self.apply_result(task, result)
        changed = deepcopy(receipt)
        row = next(f for f in changed['documents'][0]['fields'] if f['key'] == 'borrowers')['row_results'][0]
        row['cells']['source_column']['raw_value'] += ' additional retained source'
        _, calls = self.execute(task, changed)
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:borrowers'])
        self.assertNotEqual(changed, receipt)

    def test_native_source_pages_change_redecides_same_field_with_same_file_hash(self):
        task, receipt = fixture()
        task.documents[0].fields['_field_edits'] = [{'field_key': 'facility_terms'}]
        receipt['documents'][0]['source_text_pages'] = [dict(page=1, text='Original native source',
                                                          field_keys=['borrowers'])]
        result, _ = self.execute(task, receipt)
        self.apply_result(task, result)
        old_basis = deepcopy(next(f for f in result['documents'][0]['fields']
                                  if f['key'] == 'borrowers')['ai_resolution_basis'])
        _, repeated = self.execute(task, receipt)
        self.assertEqual(repeated, [])
        changed = deepcopy(receipt)
        changed['documents'][0]['source_text_pages'][0]['text'] = 'Changed native source'
        updated, calls = self.execute(task, changed)
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:borrowers'])
        self.assertEqual(calls[0]['documents'][0]['source_text_pages'], changed['documents'][0]['source_text_pages'])
        machine = next(f for f in updated['documents'][0]['fields'] if f['key'] == 'borrowers')
        self.assertEqual(machine['ai_resolution_basis']['source_sha256'], 'original-sha')
        self.assertNotEqual(machine['ai_resolution_basis'], old_basis)
        self.assertEqual(receipt['documents'][0]['source_text_pages'][0]['text'], 'Original native source')

    def test_human_null_and_current_verification_override_revision(self):
        task, receipt = fixture()
        doc = task.documents[0]
        doc.fields['borrowers'] = None
        doc.fields['_field_edits'] = [{'field_key': 'borrowers'}]
        doc.field_verifications = [SimpleNamespace(id=1, field_key='facility_terms', status='confirmed')]
        _, calls = self.execute(task, receipt)
        self.assertEqual(calls, [])
        self.assertIsNone(doc.fields['borrowers'])

    def test_expired_verification_does_not_suppress_changed_definition(self):
        task, receipt = fixture()
        doc = task.documents[0]
        doc.field_verifications = [SimpleNamespace(id=1, field_key='facility_terms', status='confirmed')]
        doc.fields['_field_verification_bindings'] = {'1': {'sha256': 'obsolete'}}
        _, calls = self.execute(task, receipt)
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:borrowers', 'FOL:facility_terms'])

    def test_failure_preserves_old_work_and_history_retries_then_stops_after_success(self):
        for kind in ('item', 'missing', 'duplicate', 'invalid', 'transport'):
            with self.subTest(kind=kind):
                task, receipt = fixture()
                old_value = deepcopy(task.documents[0].fields['borrowers'])
                def fail(payload):
                    if kind == 'transport':
                        raise RuntimeError('synthetic local failure')
                    good = answer('FOL:facility_terms', None)
                    bad = answer('FOL:borrowers', [{'name': 'not applied'}])
                    if kind == 'item': bad['error'] = 'local adapter failure'
                    if kind == 'invalid': bad['value_origin'] = 'human'
                    return {'items': [good] + ([] if kind == 'missing' else [bad, bad] if kind == 'duplicate' else [bad]),
                            'model_trace': []}
                failed, _ = self.execute(task, receipt, runner=fail)
                self.apply_result(task, failed)
                self.assertEqual(task.documents[0].fields['borrowers'], old_value)
                stored = task.documents[0].fields['_parsing_current']['fields']['borrowers']['machine']
                self.assertTrue(stored['resolution_error'])
                self.assertFalse(has_field_resolution(stored))
                self.assertIn('old_sdk_answer', json.dumps(stored['ai_resolution']))
                retried, calls = self.execute(task, receipt, {'borrowers': [{'name': 'New'}]})
                ids = [i['id'] for i in calls[0]['items']]
                self.assertIn('FOL:borrowers', ids)
                if kind != 'transport': self.assertEqual(ids, ['FOL:borrowers'])
                self.assertNotIn('OLD_SDK_REASON_', json.dumps(calls))
                self.apply_result(task, retried)
                final = task.documents[0].fields['_parsing_current']['fields']['borrowers']['machine']
                self.assertNotIn('resolution_error', final)
                self.assertTrue(has_field_resolution(final))
                _, repeated = self.execute(task, receipt)
                self.assertEqual(repeated, [])

    def test_standalone_success_stamps_actual_basis_and_reuses_legal_null(self):
        task, receipt = fixture()
        # Actual parser result input can itself contain historical SDK decisions.
        receipt['documents'][0]['fields'] = [deepcopy(a['machine']) for a in
            task.documents[0].fields['_parsing_current']['fields'].values()]
        calls = []
        def run(operation, payload):
            calls.append(deepcopy(payload))
            return {'items': [answer(i['id'], None) for i in payload['items']], 'model_trace': []}
        result = resolve_parse_fields(receipt, runner=run)
        resolve_parse_fields(result, runner=run)
        self.assertEqual(len(calls), 1)
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:borrowers', 'FOL:facility_terms'])


class NativeSourceRefreshTests(unittest.TestCase):
    """Real source binding with a controlled PDF reader; no SDK/DB/network."""
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.create_connection', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start(); self.addCleanup(guard.stop)
        self.functions = refresh_functions()
        visual = patch('app.parsing.selective_visual.refresh_visual_sources', return_value={})
        visual.start(); self.addCleanup(visual.stop)
        self.task, self.receipt = fixture()
        folder = TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root/'original.pdf'
        self.path.write_bytes(b'controlled-pdf-reader-original')
        self.digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.receipt['documents'][0]['source_sha256'] = self.digest
        for key in ('_parsing', '_parsing_current'):
            self.task.documents[0].fields[key]['source_sha256'] = self.digest
        retain_other_field_decisions(self.task, self.receipt)
        root_patch = patch('app.config.UPLOAD_DIR', self.root)
        root_patch.start(); self.addCleanup(root_patch.stop)
        self.reads = []
        self.texts = ['Page one original', 'Unrelated page', 'Page three original']
        def page(index):
            def extract():
                self.reads.append(index + 1)
                value = self.texts[index]
                if isinstance(value, Exception): raise value
                return value
            return SimpleNamespace(extract_text=extract)
        reader = patch('pdfplumber.open', side_effect=lambda path: nullcontext(
            SimpleNamespace(pages=[page(i) for i in range(len(self.texts))])))
        reader.start(); self.addCleanup(reader.stop)
        self.set_page('facility_terms', 3)

    def set_page(self, key, page):
        field = next(f for f in self.receipt['documents'][0]['fields'] if f['key'] == key)
        field['row_results'][0]['cells']['source_column']['sources'][0]['page'] = page

    def execute(self, task=None, receipt=None):
        captured = []
        def run(operation, payload):
            self.assertEqual(operation, 'field_resolution')
            captured.append(deepcopy(payload))
            return {'items': [answer(item['id'], None) for item in payload['items']], 'model_trace': []}
        result = self.functions['_resolve_cached_result'](task or self.task, receipt or self.receipt,
            'offline-task-version', runner=run)
        return result, captured

    def apply(self, result):
        return self.functions['apply_document'](self.task.documents[0], result['documents'][0], actor_id=5,
            resolution=result['field_resolution'], resolve_with_ai=True)

    def test_native_source_scoped_pages_enter_sdk_and_success_reuses_basis(self):
        original = deepcopy(self.task.documents[0].fields['_parsing'])
        receipt = deepcopy(self.receipt)
        result, calls = self.execute()
        self.assertEqual([item['id'] for item in calls[0]['items']], ['FOL:borrowers', 'FOL:facility_terms'])
        pages = calls[0]['documents'][0]['source_text_pages']
        self.assertEqual([p['page'] for p in pages], [1, 3])
        self.assertEqual([p['field_keys'] for p in pages], [['borrowers'], ['facility_terms']])
        self.assertTrue(all(p['source_sha256'] == self.digest and p['method'] == 'pdf_native_text' for p in pages))
        self.assertTrue(all('bbox' not in p and 'block_id' not in p for p in pages))
        self.assertEqual(self.reads, [1, 3])
        self.assertEqual(self.receipt, receipt)
        self.apply(result)
        again, repeated = self.execute()
        self.assertEqual(repeated, [])
        self.assertEqual(again['field_resolution']['attempted_ids'], [])
        self.assertFalse(self.apply(again))
        self.assertEqual(self.task.documents[0].fields['_parsing'], original)
        # Definitions without a changed source/revision retain their old nulls.
        for key, audit in original['fields'].items():
            if key not in ('borrowers', 'facility_terms'):
                actual = self.task.documents[0].fields['_parsing_current']['fields'][key]
                self.assertEqual(actual['final_value'], audit['final_value'])
                self.assertEqual(actual['status'], audit['status'])
                old_machine, machine = audit['machine'], actual['machine']
                for fact in ('value', 'verification_status', 'reason', 'reminder', 'ai_resolution_basis'):
                    self.assertEqual(machine.get(fact), old_machine.get(fact))
                metadata = {'citation_check_version', 'location_status', 'scope'}
                self.assertEqual({k:v for k,v in machine.items() if k not in metadata},
                                 {k:v for k,v in old_machine.items() if k not in metadata})

    def test_shared_page_scope_changes_do_not_change_other_fields_basis(self):
        self.set_page('facility_terms', 1)
        result, calls = self.execute()
        self.assertEqual(self.reads, [1])
        self.assertEqual(calls[0]['documents'][0]['source_text_pages'][0]['field_keys'], ['borrowers', 'facility_terms'])
        self.apply(result)
        self.task.documents[0].fields['_field_edits'] = [{'field_key': 'facility_terms'}]
        again, repeated = self.execute()
        self.assertEqual(repeated, [])
        source = deepcopy(again['documents'][0])
        self.assertEqual(source['source_text_pages'][0]['field_keys'], ['borrowers'])
        f = next(f for f in source['fields'] if f['key'] == 'borrowers')
        self.assertTrue(has_field_resolution(f, field_resolution_definitions('FACILITY_LETTER')['borrowers'], source))
        # Same-field content changes still invalidate the basis.
        self.texts[0] = 'Changed original page text'
        _, changed = self.execute()
        self.assertEqual([i['id'] for i in changed[0]['items']], ['FOL:borrowers'])

    def test_human_and_legal_null_fields_do_not_expand_page_reads(self):
        self.task.documents[0].fields['_field_edits'] = [{'field_key': 'borrowers'}]
        result, calls = self.execute()
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:facility_terms'])
        self.assertEqual(self.reads, [3])
        self.apply(result)
        _, repeated = self.execute()
        self.assertEqual(repeated, [])

    def test_path_hash_and_receipt_failures_keep_bad_document_out_and_continue_other(self):
        for mode in ('hash', 'path', 'type', 'receipt_hash'):
            with self.subTest(mode=mode):
                task, receipt = deepcopy(self.task), deepcopy(self.receipt)
                good = deepcopy(task.documents[0]); good.id = 2; good.doc_code = 'OTHER'
                good.pdf_file = 'uploads/other.pdf'
                for key in ('_parsing', '_parsing_current'):
                    good.fields[key]['source_doc_code'] = 'OTHER'
                self.root.joinpath('other.pdf').write_bytes(self.path.read_bytes())
                other = deepcopy(receipt['documents'][0]); other.update(doc_code='OTHER', pdf_file=good.pdf_file)
                retain_other_field_decisions(SimpleNamespace(documents=[good]), {'documents': [other]})
                task.documents.append(good); receipt['documents'].append(other)
                if mode == 'hash':
                    task.documents[0].fields['_parsing']['source_sha256'] = 'different'
                    receipt['documents'][0]['source_sha256'] = 'different'
                elif mode == 'path':
                    task.documents[0].pdf_file = receipt['documents'][0]['pdf_file'] = 'uploads/../outside.pdf'
                elif mode == 'type': receipt['documents'][0]['type_code'] = 'COMMERCIAL_CONTRACT'
                else: receipt['documents'][0]['source_sha256'] = 'different'
                original = deepcopy(task.documents[0].fields)
                result, calls = self.execute(task, receipt)
                self.assertEqual([i['id'] for i in calls[0]['items']], ['OTHER:borrowers', 'OTHER:facility_terms'])
                self.assertEqual([d['doc_code'] for d in result['documents']], ['OTHER'])
                self.assertIn('SOURCE_BINDING_MISMATCH', [e['code'] for e in result['field_resolution']['errors']])
                self.assertEqual(task.documents[0].fields, original)

    def test_empty_or_failed_page_is_a_gap_other_source_survives(self):
        for bad, expected in [('', 'NATIVE_SOURCE_PAGE_EMPTY'), (ValueError('unreadable'), 'NATIVE_SOURCE_PAGE_FAILED')]:
            with self.subTest(expected=expected):
                self.texts[0] = bad
                result, calls = self.execute()
                doc = calls[0]['documents'][0]
                self.assertEqual([p['page'] for p in doc['source_text_pages']], [3])
                self.assertIn(expected, [i['code'] for i in doc['source_text_issues']])
                sent = next(f for f in doc['fields'] if f['key'] == 'borrowers')
                old = next(f for f in self.receipt['documents'][0]['fields'] if f['key'] == 'borrowers')
                self.assertEqual(sent['row_results'], old['row_results'])
                self.assertEqual(len(calls[0]['items']), 2)

    def test_out_of_range_keeps_local_gap_but_missing_scope_reads_bound_native_text(self):
        self.set_page('borrowers', 99)
        result, calls = self.execute()
        self.assertEqual([i['id'] for i in calls[0]['items']], ['FOL:borrowers', 'FOL:facility_terms'])
        doc = calls[0]['documents'][0]
        self.assertEqual(self.reads, [3])
        self.assertEqual([p['page'] for p in doc['source_text_pages']], [3])
        self.assertEqual(doc['source_text_issues'], [{'doc_code': 'FOL', 'page': 99,
            'field_keys': ['borrowers'], 'code': 'NATIVE_SOURCE_PAGE_OUT_OF_RANGE'}])
        self.assertEqual(result['field_resolution']['errors'], [])
        sent = next(f for f in doc['fields'] if f['key'] == 'borrowers')
        old = next(f for f in self.receipt['documents'][0]['fields'] if f['key'] == 'borrowers')
        self.assertEqual(sent['row_results'], old['row_results'])
        self.reads.clear()
        self.set_page('borrowers', 1)
        next(f for f in self.receipt['documents'][0]['fields'] if f['key'] == 'borrowers')['row_results'] = []
        original = deepcopy(self.task.documents[0].fields['_parsing'])
        result, calls = self.execute()
        self.assertEqual(self.reads, [1, 2, 3])
        pages = calls[0]['documents'][0]['source_text_pages']
        self.assertEqual([p['text'] for p in pages], self.texts)
        self.assertEqual([p['field_keys'] for p in pages],
                         [['borrowers'], ['borrowers'], ['borrowers', 'facility_terms']])
        self.assertEqual(calls[0]['documents'][0]['source_text_issues'], [])
        self.assertTrue(all(p['source_sha256'] == self.digest and 'bbox' not in p for p in pages))
        self.apply(result)
        self.assertEqual(self.task.documents[0].fields['_parsing'], original)
        self.assertEqual(self.execute()[1], [])


if __name__ == '__main__':
    unittest.main()
