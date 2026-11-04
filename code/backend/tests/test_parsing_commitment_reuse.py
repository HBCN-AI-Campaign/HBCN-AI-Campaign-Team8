"""Existing commitment decisions retry once after correcting their meaning."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.parsing.pipeline import field_resolution_definitions, has_field_resolution
from tests.test_parsing_definition_reuse import fixture, refresh_functions, answer


class CommitmentReuseTests(unittest.TestCase):
    def test_old_facility_status_is_redecided_and_applied_without_rewriting_receipt(self):
        self._redecide('commitment', 'Uncommitted revolving facilities')

    def test_old_loan_tenor_is_redecided_as_interest_period_then_reused(self):
        self._redecide('interest_period', 'Longest loan tenor is 12 months')

    def _redecide(self, key, old_value):
        task, receipt = fixture()
        bound = task.documents[0]
        quote, new_value = (
            ('The Borrower shall provide financial statements.', 'Borrower must provide financial statements.')
            if key == 'commitment' else
            ('The Interest Period equals the initial tenor or another agreed period.',
             'Initial tenor or another period agreed by the parties.'))
        audit = bound.fields['_parsing_current']['fields'][key]
        audit['final_value'] = bound.fields[key] = old_value
        audit['machine'].update(value=old_value, effective_value=old_value,
                                reason='OLD_STATUS_REASON')
        audit['machine']['ai_resolution'].update(value=old_value, reason='OLD_STATUS_REASON')
        audit['machine'].pop('ai_resolution_basis', None)
        # This isolated technical replay leaves the other fixture fields alone.
        bound.fields['_field_edits'] = [{'field_key': k} for k in bound.fields
                                         if not k.startswith('_') and k != key]
        original = deepcopy(bound.fields['_parsing'])
        definition = field_resolution_definitions('FACILITY_LETTER')[key]
        self.assertFalse(has_field_resolution(audit['machine'], definition))
        document = receipt['documents'][0]
        document['source_text_pages'] = [dict(page=1, text=quote,
            method='pdf_native_text', source_sha256='original-sha', field_keys=[key])]
        calls = []

        def runner(operation, payload):
            calls.append(deepcopy(payload))
            self.assertEqual([item['id'] for item in payload['items']], ['FOL:' + key])
            self.assertNotIn(old_value, json.dumps(payload))
            self.assertNotIn('OLD_STATUS_REASON', json.dumps(payload))
            item = answer('FOL:' + key, new_value)
            item['evidence_refs'] = [dict(doc_code='FOL', page=1,
                text=quote, bbox=None)]
            return {'items': [item], 'model_trace': []}

        functions = refresh_functions()
        # This DTO fixture has no original PDF; binding is verified separately
        # with the real source during the SDK comparison.
        functions['_native_source_pages'] = lambda *args: ([], [])
        with patch('app.parsing.selective_visual.refresh_visual_sources', return_value={}):
            result = functions['_resolve_cached_result'](task, receipt, 'commitment-probe', runner=runner)
        self.assertTrue(functions['apply_document'](bound, result['documents'][0], actor_id=5,
            resolution=result['field_resolution'], resolve_with_ai=True))
        self.assertEqual(bound.fields[key], new_value)
        self.assertEqual(bound.fields['_parsing'], original)
        self.assertEqual(bound.fields['_parsing_current']['fields'][key]['machine']['verification_status'],
                         'needs_review')
        with patch('app.parsing.selective_visual.refresh_visual_sources', return_value={}):
            functions['_resolve_cached_result'](task, receipt, 'same-source-probe', runner=runner)
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
