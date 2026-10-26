"""LOCAL-F1: document diagnostics stay scoped; no service, network or DB writes."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from app.business_review.parsing_refresh import apply_document


class DocumentResolutionScopeTests(unittest.TestCase):
    def make_document(self, code, type_code):
        machine = {'key': 'amount', 'value': '10.00', 'effective_value': '10.00',
                   'status': 'accepted', 'verification_status': 'verified', 'required': False,
                   'value_origin': 'ai', 'ai_resolution_applied': True}
        doc = SimpleNamespace(doc_code=code, type_code=type_code, pdf_file=f'uploads/{code}.pdf',
            field_sources={'amount': {'page': 1}}, field_verifications=[],
            fields={'amount': '10.00', '_parsing': {'source_doc_code': code, 'source_sha256': code,
                'fields': {'amount': {'machine': deepcopy(machine), 'status': 'accepted', 'final_value': '10.00'}}}})
        refreshed = {'doc_code': code, 'type_code': type_code, 'pdf_file': doc.pdf_file,
                     'source_sha256': code, 'fields': [machine], 'issues': []}
        return doc, refreshed

    def test_one_fol_failure_does_not_pollute_other_six_documents_or_erase_task_diagnostics(self):
        types = ['FACILITY_LETTER', 'COMMERCIAL_CONTRACT', 'PROFORMA_INVOICE',
                 'CUSTOMS_DECLARATION', 'DRAWDOWN_INSTRUCTION', 'PAYMENT_INSTRUCTION', 'WAYBILL']
        codes = [f'{kind}-01' for kind in types]
        errors = [{'id': f'{codes[0]}:field_{index}', 'code': 'INVALID_AI_FIELD_DTO'} for index in range(19)]
        errors += [{'doc_code': codes[0], 'code': 'SDK_FIELD_RESOLUTION_PARTIAL_ERROR'},
                   {'run_id': 'run-1', 'code': 'UNSCOPED_TASK_DIAGNOSTIC'}]
        resolution = {'errors': errors, 'attempted_ids': [f'{code}:amount' for code in codes],
                      'applied_ids': [f'{code}:amount' for code in codes], 'model_trace': [{'route': 'offline_stub'}]}
        original_resolution = deepcopy(resolution)
        for index, (kind, code) in enumerate(zip(types, codes)):
            with self.subTest(document=code):
                doc, refreshed = self.make_document(code, kind)
                apply_document(doc, refreshed, actor_id=3, resolution=resolution, resolve_with_ai=True)
                summary = doc.fields['_parsing_current']['field_resolution']
                self.assertEqual(summary['errors'], errors[:20] if index == 0 else [])
                self.assertEqual(summary['status'], 'partial_error' if index == 0 else 'completed')
                self.assertEqual(summary['attempted_ids'], [f'{code}:amount'])
                self.assertEqual(summary['applied_ids'], [f'{code}:amount'])
                self.assertEqual(doc.fields['amount'], '10.00')
        self.assertEqual(resolution, original_resolution)

    def test_source_doc_identity_is_used_and_failed_value_source_are_preserved(self):
        doc, refreshed = self.make_document('FACILITY_LETTER-01', 'FACILITY_LETTER')
        doc.doc_code = 'DISPLAY-ALIAS'
        old_source = deepcopy(doc.field_sources)
        refreshed['fields'][0].update(value=None, effective_value=None)
        own_error = {'id': 'FACILITY_LETTER-01:amount', 'code': 'SDK_FIELD_RESOLUTION_ITEM_ERROR'}
        resolution = {'errors': [own_error, {'doc_code': 'WAYBILL-01', 'code': 'SDK_FIELD_RESOLUTION_PARTIAL_ERROR'}],
                      'attempted_ids': ['FACILITY_LETTER-01:amount'], 'applied_ids': []}
        apply_document(doc, refreshed, actor_id=3, resolution=resolution, resolve_with_ai=True)
        summary = doc.fields['_parsing_current']['field_resolution']
        self.assertEqual(summary['errors'], [own_error])
        self.assertEqual(summary['status'], 'partial_error')
        self.assertEqual(doc.fields['amount'], '10.00')
        self.assertEqual(doc.field_sources, old_source)
        self.assertEqual(summary['preserved_fields'][0]['error'], own_error)

    def test_unscoped_run_error_stays_task_level_not_every_document(self):
        doc, refreshed = self.make_document('WAYBILL-01', 'WAYBILL')
        resolution = {'errors': [{'code': 'SOURCE_RECEIPT_UNAVAILABLE', 'run_id': 'run-1'}],
                      'attempted_ids': [], 'applied_ids': []}
        original = deepcopy(resolution)
        apply_document(doc, refreshed, actor_id=3, resolution=resolution)
        self.assertEqual(doc.fields['_parsing_current']['field_resolution']['errors'], [])
        self.assertEqual(resolution, original)


if __name__ == '__main__':
    unittest.main()
