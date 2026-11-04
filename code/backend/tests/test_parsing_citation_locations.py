"""Offline citation-location contracts; synthetic inputs, no services or PDFs."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import ast
import unittest
from unittest.mock import patch

from app.parsing.current import current_parsing
from app.parsing.pipeline import _bind_evidence_locations, resolve_parse_fields
from tests.test_parsing_sdk_resolution import receipt


BOX = [.1, .2, .8, .3]


def document():
    value = receipt()['documents'][0]
    value.update(page_count=4, source_text_pages=[dict(page=2, text='Original source quotation.',
        method='pdf_native_text', source_sha256=value['source_sha256'])])
    return value


def original_block():
    return dict(block_id='p2b1', page=2, text='Original source quotation.',
                method='textin_sdk', bbox=deepcopy(BOX))


def citation(page=2, **changes):
    return dict(doc_code='PAY1', page=page, text='original source quotation.', **changes)


def saved_document(revised):
    """A legacy successful receipt with a stale locator and no human override."""
    old_fields = deepcopy(revised['fields'])
    field = old_fields[0]
    field.pop('citation_check_version', None)
    field['evidence_refs'] = [citation(page=3, bbox=deepcopy(BOX))]
    field['ai_resolution']['evidence_refs'] = deepcopy(field['evidence_refs'])
    field.update(source={'page': 3, 'bbox': deepcopy(BOX)}, scope={'pages': [3]}, location_status='available')
    audits = {field['key']: {'machine': field, 'final_value': field.get('value'),
                            'status': field.get('status')} for field in old_fields}
    original = {'source_sha256': revised['source_sha256'], 'source_doc_code': 'PAY1', 'fields': audits}
    fields = {field['key']: deepcopy(field.get('value')) for field in old_fields}
    fields.update(_parsing=deepcopy(original), _parsing_current=deepcopy(original))
    return SimpleNamespace(doc_code='PAY1', type_code=revised['type_code'], fields=fields,
        pdf_file=revised['pdf_file'], field_verifications=[],
        field_sources={'amount': {'page': 3, 'bbox': deepcopy(BOX)}})


class CitationLocationTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.create_connection', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('OFFLINE_CITATION_CONTRACT'))
            guard.start()
            self.addCleanup(guard.stop)

    def bind(self, doc=None, refs=None, **kwargs):
        return _bind_evidence_locations(doc or document(), refs or [citation()], **kwargs)

    def test_same_page_native_quote_without_bbox_is_source_verified(self):
        doc, refs = document(), [citation()]
        before = deepcopy((doc, refs))
        ref = self.bind(doc, refs)[0]
        self.assertEqual(ref['citation_status'], 'verified')
        self.assertEqual(ref['page'], 2)
        self.assertIsNone(ref['bbox'])
        self.assertEqual((doc, refs), before)

    def test_other_page_is_not_silently_corrected(self):
        ref = self.bind(refs=[citation(page=3)])[0]
        self.assertEqual(ref['citation_status'], 'unverified')
        self.assertEqual(ref['reported_page'], 3)
        self.assertNotIn('page', ref)
        self.assertIsNone(ref['bbox'])
        self.assertEqual(ref['text'], 'original source quotation.')

    def test_ocr_quote_and_its_real_rectangle_stay_bound(self):
        doc = document()
        doc.pop('source_text_pages')
        doc['fields'][0]['candidates'] = [{'evidence': [original_block()]}]
        ref = self.bind(doc, [citation(bbox=deepcopy(BOX))])[0]
        self.assertEqual(ref['citation_status'], 'verified')
        self.assertEqual(ref['bbox'], BOX)

    def test_real_rectangle_of_different_text_cannot_locate_quote(self):
        doc = document()
        block = original_block()
        block['text'] = 'Another paragraph on the same page.'
        doc['fields'][0]['candidates'] = [{'evidence': [block]}]
        ref = self.bind(doc, [citation(bbox=deepcopy(BOX))])[0]
        self.assertEqual(ref['citation_status'], 'verified')  # native page still proves text
        self.assertIsNone(ref['bbox'])
        self.assertEqual(ref['reported_bbox'], BOX)

    def test_same_page_quote_does_not_adopt_an_invented_rectangle(self):
        doc = document()
        doc['fields'][0]['candidates'] = [{'evidence': [original_block()]}]
        invented = [.2, .4, .8, .5]
        ref = self.bind(doc, [citation(bbox=invented)])[0]
        self.assertEqual(ref['citation_status'], 'verified')
        self.assertIsNone(ref['bbox'])
        self.assertEqual(ref['reported_bbox'], invented)

    def test_image_transcription_does_not_prove_itself(self):
        doc = document()
        doc.pop('source_text_pages')
        block = original_block()
        block.update(method='vision_image', text_origin='model_transcription')
        doc['fields'][0]['candidates'] = [{'evidence': [block]}]
        ref = self.bind(doc, [citation(bbox=deepcopy(BOX))])[0]
        self.assertEqual(ref['citation_status'], 'unverified')
        self.assertNotIn('page', ref)
        self.assertIsNone(ref['bbox'])

    def test_old_answers_and_model_cell_sources_cannot_prove_quote(self):
        doc = document()
        doc.pop('source_text_pages')
        field = doc['fields'][0]
        block = original_block()
        field.update(evidence_refs=[block], ai_resolution={'evidence_refs': [block]},
                     candidates=[{'original': block, 'cell_sources': [block], 'value': block}],
                     row_results=[{'original': block, 'value': block}])
        self.assertEqual(self.bind(doc)[0]['citation_status'], 'unverified')

    def test_native_page_must_match_document_hash(self):
        doc = document()
        doc['source_text_pages'][0]['source_sha256'] = 'another-original'
        self.assertEqual(self.bind(doc)[0]['citation_status'], 'unverified')

    def test_missing_page_missing_quote_and_no_source_are_not_guessed(self):
        for ref in ({'doc_code': 'PAY1', 'text': 'Original source quotation.'},
                    {'doc_code': 'PAY1', 'page': 2}, citation(page=True), citation(page=9)):
            with self.subTest(ref=ref):
                result = self.bind(refs=[ref])[0]
                self.assertEqual(result['citation_status'], 'unverified')
                self.assertNotIn('page', result)
        doc = document()
        doc.pop('source_text_pages')
        self.assertEqual(self.bind(doc)[0]['citation_status'], 'unverified')

    def test_cross_page_quote_is_not_proved_by_concatenating_pages(self):
        doc = document()
        doc['source_text_pages'][0]['text'] = 'Original source'
        doc['source_text_pages'].append(dict(page=3, text='quotation.', method='pdf_native_text',
                                              source_sha256=doc['source_sha256']))
        self.assertEqual(self.bind(doc)[0]['citation_status'], 'unverified')

    def test_ocr_html_whitespace_and_case_use_comparison_view(self):
        doc = document()
        doc.pop('source_text_pages')
        block = original_block()
        block['text'] = '<p>Original <b>source</b>\nquotation.</p>'
        doc['fields'][0]['row_results'] = [{'cells': {'name': {'sources': [block]}}}]
        self.assertEqual(self.bind(doc)[0]['citation_status'], 'verified')
        self.assertEqual(block['text'], '<p>Original <b>source</b>\nquotation.</p>')

    def test_wrong_document_cannot_reuse_other_document_quote(self):
        ref = citation()
        ref['doc_code'] = 'OTHER'
        self.assertEqual(self.bind(refs=[ref])[0]['citation_status'], 'unverified')

    def test_nested_locator_is_cleared_with_original_report_retained(self):
        ref = citation(page=3, bbox=deepcopy(BOX), source={'page': 3, 'bbox': deepcopy(BOX),
                                                        'pdf_file': 'uploads/original.pdf'})
        result = self.bind(refs=[ref])[0]
        self.assertEqual(result['reported_source_location'], {'page': 3, 'bbox': BOX})
        self.assertNotIn('page', result['source'])
        self.assertNotIn('bbox', result['source'])
        self.assertEqual(result['source']['pdf_file'], 'uploads/original.pdf')

    def test_disagreeing_nested_page_does_not_leave_a_locator(self):
        result = self.bind(refs=[citation(source={'page': 3, 'bbox': deepcopy(BOX)})])[0]
        self.assertEqual(result['citation_status'], 'unverified')
        self.assertNotIn('page', result)
        self.assertNotIn('page', result['source'])

    def test_fresh_model_cannot_supply_its_own_check_receipt(self):
        result = self.bind(refs=[citation(page=3, citation_status='verified',
            citation_check_version='source-page-v1', reported_page=2)])[0]
        self.assertEqual(result['reported_page'], 3)
        self.assertEqual(result['citation_status'], 'unverified')

    def resolve(self, doc, refs):
        calls = []
        def run(operation, payload):
            calls.append((operation, deepcopy(payload)))
            return {'items': [dict(id=item['id'], value='42.50' if item['definition']['key']=='amount' else None,
                value_origin='ai', verification_status='conflict' if item['definition']['key']=='amount' else 'missing',
                confidence=None, reason='Retain model business judgement', reminder=['Independent reminder'],
                evidence_refs=deepcopy(refs) if item['definition']['key']=='amount' else [])
                for item in payload['items']], 'model_trace': []}
        result = resolve_parse_fields({'documents': [deepcopy(doc)]}, run)
        return result, calls

    def test_unverified_citation_keeps_working_value_status_and_rule_projection(self):
        result, calls = self.resolve(document(), [citation(page=3)])
        doc = result['documents'][0]
        field = doc['fields'][0]
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['field_resolution']['errors'], [])
        self.assertEqual(field['value'], '42.50')
        self.assertEqual(field['effective_value'], '42.50')
        self.assertEqual(field['verification_status'], 'conflict')
        self.assertEqual(field['reason'], 'Retain model business judgement')
        self.assertEqual(field['reminder'], ['Independent reminder'])
        self.assertEqual(field['scope'], {'pages': []})
        self.assertIsNone(field['source'])
        self.assertEqual(field['location_status'], 'unavailable')
        self.assertEqual(doc['rule_fields']['amount']['value'], '42.50')
        self.assertEqual(doc['rule_fields']['amount']['evidence_refs'], field['evidence_refs'])
        self.assertTrue(next(f for f in doc['fields'] if f['key']=='payee')['ai_resolution_applied'])

    def test_successful_legacy_decision_rebinds_without_sdk_or_basis_change(self):
        result, _ = self.resolve(document(), [citation(page=3)])
        field = result['documents'][0]['fields'][0]
        legacy = citation(page=3, bbox=deepcopy(BOX))
        field['evidence_refs'] = [deepcopy(legacy)]
        field['ai_resolution']['evidence_refs'] = [deepcopy(legacy)]
        field.update(source={'page': 3, 'bbox': deepcopy(BOX)}, scope={'pages': [3]}, location_status='available')
        before = deepcopy(result)
        def forbidden(*_):
            self.fail('Completed SDK decisions must be reused')
        rebound = resolve_parse_fields(result, forbidden)
        checked = rebound['documents'][0]['fields'][0]
        for key in ('value', 'effective_value', 'verification_status', 'reason', 'reminder', 'ai_resolution_basis'):
            self.assertEqual(checked[key], field[key])
        self.assertEqual(checked['evidence_refs'][0]['reported_page'], 3)
        self.assertNotIn('page', checked['evidence_refs'][0])
        self.assertEqual(checked['ai_resolution']['evidence_refs'], checked['evidence_refs'])
        self.assertIsNone(checked['source'])
        self.assertEqual(checked['scope'], {'pages': []})
        self.assertEqual(resolve_parse_fields(rebound, forbidden), rebound)
        self.assertEqual(result, before)

    def test_reused_verified_quote_keeps_real_box(self):
        doc = document()
        doc['fields'][0]['candidates'] = [{'evidence': [original_block()]}]
        result, _ = self.resolve(doc, [citation(bbox=deepcopy(BOX))])
        rebound = resolve_parse_fields(result, lambda *_: self.fail('unexpected SDK'))
        field = rebound['documents'][0]['fields'][0]
        self.assertEqual(field['source'], {'page': 2, 'bbox': BOX})
        self.assertEqual(field['scope'], {'pages': [2]})
        self.assertEqual(rebound, result)

    def test_human_value_and_source_are_untouched(self):
        result, _ = self.resolve(document(), [citation(page=3)])
        field = result['documents'][0]['fields'][0]
        field.update(value='99.00', effective_value='99.00', value_origin='human',
                     source={'page': 3, 'bbox': deepcopy(BOX)}, scope={'pages': [3]})
        before = deepcopy(field)
        rebound = resolve_parse_fields(result, lambda *_: self.fail('unexpected SDK'))
        self.assertEqual(rebound['documents'][0]['fields'][0], before)

    def test_legacy_null_without_references_or_active_location_is_unchanged(self):
        result, _ = self.resolve(document(), [citation(page=3)])
        field = next(f for f in result['documents'][0]['fields'] if f['key']=='payee')
        for key in ('source', 'location_status', 'scope', 'citation_check_version'):
            field.pop(key, None)
        before = deepcopy(field)
        rebound = resolve_parse_fields(result, lambda *_: self.fail('unexpected SDK'))
        self.assertEqual(next(f for f in rebound['documents'][0]['fields'] if f['key']=='payee'), before)

    def test_task_api_projection_retains_citation_audit_and_working_value(self):
        result, _ = self.resolve(document(), [citation(page=3)])
        field = result['documents'][0]['fields'][0]
        # Compile the actual pure API projection without importing its ORM module.
        path = Path(__file__).resolve().parents[1] / 'app/business_review/verifications.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name=='field_decisions')
        namespace = {'current_parsing': current_parsing, 'effective_statuses': lambda _: {}}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), namespace)
        fields = {'amount': field['value'], '_parsing_current': {'fields': {
            'amount': {'machine': field, 'final_value': field['value'], 'status': field['status']}}}}
        projected = namespace['field_decisions'](SimpleNamespace(fields=fields, field_sources={}))['amount']
        self.assertEqual(projected['evidence_refs'][0]['reported_page'], 3)
        self.assertEqual(projected['evidence_refs'][0]['citation_status'], 'unverified')
        self.assertIsNone(projected['source'])
        self.assertTrue(projected['analysis_eligible'])
        self.assertEqual(projected['working_value'], '42.50')

    def test_existing_apply_adapter_removes_stale_locator_without_touching_original_receipt(self):
        from tests.test_parsing_definition_reuse import refresh_functions
        result, _ = self.resolve(document(), [citation(page=3)])
        revised = result['documents'][0]
        revised['pdf_file'] = 'uploads/offline.pdf'
        bound = saved_document(revised)
        original = deepcopy(bound.fields['_parsing'])
        old_machine = deepcopy(bound.fields['_parsing_current']['fields']['amount']['machine'])
        resolution = {'attempted_ids': [], 'applied_ids': [], 'errors': []}
        before_resolution = deepcopy(resolution)
        changed = refresh_functions()['apply_document'](bound, revised, actor_id=5,
            resolution=resolution, resolve_with_ai=True)
        self.assertTrue(changed)
        self.assertNotIn('amount', bound.field_sources)
        self.assertEqual(bound.fields['amount'], '42.50')
        self.assertEqual(bound.fields['_parsing'], original)
        self.assertEqual(resolution, before_resolution)
        machine = bound.fields['_parsing_current']['fields']['amount']['machine']
        for key in ('value', 'verification_status', 'reason', 'reminder', 'ai_resolution_basis'):
            self.assertEqual(machine[key], old_machine[key])
        ref = machine['evidence_refs'][0]
        self.assertEqual(ref['reported_page'], 3)
        self.assertNotIn('page', ref)
        self.assertFalse(refresh_functions()['apply_document'](bound, revised, actor_id=5,
            resolution=resolution, resolve_with_ai=True))

    def test_apply_rebinding_requires_same_identity_and_successful_unchanged_basis(self):
        from tests.test_parsing_definition_reuse import refresh_functions
        for scenario in ('identity', 'basis', 'previous_failure', 'current_failure'):
            with self.subTest(scenario=scenario):
                result, _ = self.resolve(document(), [citation(page=3)])
                revised = result['documents'][0]
                revised['pdf_file'] = 'uploads/offline.pdf'
                bound = saved_document(revised)
                prior = bound.fields['_parsing_current']['fields']['amount']['machine']
                resolution = {'attempted_ids': [], 'applied_ids': [], 'errors': []}
                if scenario=='identity':
                    revised['doc_code'] = 'OTHER'
                elif scenario=='basis':
                    revised['fields'][0]['ai_resolution_basis'] = {'different': 'source'}
                elif scenario=='previous_failure':
                    prior['resolution_error'] = {'code': 'previous_error'}
                else:
                    resolution['errors'] = [{'id': 'PAY1:amount', 'code': 'current_error'}]
                old_refs = deepcopy(prior['evidence_refs'])
                refresh_functions()['apply_document'](bound, revised, actor_id=5,
                    resolution=resolution, resolve_with_ai=True)
                machine = bound.fields['_parsing_current']['fields']['amount']['machine']
                self.assertEqual(machine['evidence_refs'], old_refs)
                self.assertEqual(bound.field_sources['amount'], {'page': 3, 'bbox': BOX})

    def test_apply_rebinding_preserves_successful_null(self):
        from tests.test_parsing_definition_reuse import refresh_functions
        result, _ = self.resolve(document(), [citation(page=3)])
        revised = result['documents'][0]
        revised['pdf_file'] = 'uploads/offline.pdf'
        revised['fields'][0].update(value=None, effective_value=None)
        revised['fields'][0]['ai_resolution']['value'] = None
        bound = saved_document(revised)
        refresh_functions()['apply_document'](bound, revised, actor_id=5,
            resolution={'attempted_ids': [], 'applied_ids': [], 'errors': []}, resolve_with_ai=True)
        self.assertIsNone(bound.fields['amount'])
        self.assertIsNone(bound.fields['_parsing_current']['fields']['amount']['machine']['value'])
        self.assertNotIn('amount', bound.field_sources)

    def test_unverified_pipeline_location_preserves_non_location_provenance(self):
        doc = document()
        provenance = {'method': 'textin_sdk', 'quote': 'Independent original OCR text',
                      'source_sha256': doc['source_sha256'], 'block_id': 'p2b1'}
        doc['fields'][0]['source'] = {**deepcopy(provenance), 'page': 3, 'bbox': deepcopy(BOX)}
        doc['fields'][0]['candidates'] = [{'evidence': [original_block()]}]
        original_candidates = deepcopy(doc['fields'][0]['candidates'])
        result, _ = self.resolve(doc, [citation(page=3)])
        field = result['documents'][0]['fields'][0]
        self.assertEqual(field['source'], provenance)
        self.assertEqual(field['location_status'], 'unavailable')
        self.assertEqual(field['candidates'], original_candidates)
        self.assertTrue(all(ref.get('bbox') is None for ref in field['evidence_refs']))

    def test_apply_only_clears_active_location_and_keeps_independent_ocr_provenance(self):
        from tests.test_parsing_definition_reuse import refresh_functions
        result, _ = self.resolve(document(), [citation(page=3)])
        revised = result['documents'][0]
        revised['pdf_file'] = 'uploads/offline.pdf'
        bound = saved_document(revised)
        provenance = {'method': 'textin_sdk', 'quote': 'Independent original OCR text',
                      'block_id': 'p2b1', 'ocr_sources': [original_block()]}
        bound.field_sources['amount'].update(deepcopy(provenance))
        original = deepcopy(bound.fields['_parsing'])
        refresh_functions()['apply_document'](bound, revised, actor_id=5,
            resolution={'attempted_ids': [], 'applied_ids': [], 'errors': []}, resolve_with_ai=True)
        self.assertEqual(bound.field_sources['amount'], provenance)
        machine = bound.fields['_parsing_current']['fields']['amount']['machine']
        self.assertEqual(machine['source'], provenance)
        self.assertEqual(machine['location_status'], 'unavailable')
        self.assertTrue(all(ref.get('bbox') is None for ref in machine['evidence_refs']))
        self.assertEqual(bound.fields['_parsing'], original)
        self.assertNotIn('page', bound.field_sources['amount'])
        self.assertNotIn('bbox', bound.field_sources['amount'])


if __name__ == '__main__':
    unittest.main()
