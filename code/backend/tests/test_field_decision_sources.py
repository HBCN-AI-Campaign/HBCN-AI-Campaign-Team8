"""Manual corrections must not borrow the coordinates of a different value."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.verifications import field_decisions


class FieldDecisionSourceTests(unittest.TestCase):
    def make_document(self, value='100', *, edited=False, source=None):
        old_source = {'doc_code': 'DD-01', 'page': 1, 'bbox': [0.1, 0.1, 0.2, 0.2]}
        fields = {'amount': value, '_parsing': {'fields': {'amount': {
            'final_value': '100', 'status': 'accepted', 'machine': {
                'value': '100', 'source': old_source,
                'evidence_refs': [{**old_source, 'text': '100'}]}}}}}
        if edited:
            fields['_field_edits'] = [{'field_key': 'amount', 'old_value': '100', 'new_value': value}]
        return SimpleNamespace(fields=fields, field_sources={'amount': source} if source else {},
            field_verifications=[]), old_source

    def test_human_new_value_without_source_does_not_inherit_old_box(self):
        document, _ = self.make_document('200', edited=True)
        old_receipt = deepcopy(document.fields['_parsing'])
        decision = field_decisions(document)['amount']
        self.assertEqual(decision['working_value'], '200')
        self.assertEqual(decision['value_origin'], 'human')
        self.assertIsNone(decision['source'])
        self.assertEqual(decision['evidence_refs'], [])
        self.assertEqual(document.fields['_parsing'], old_receipt)

    def test_human_new_value_preserves_its_explicit_source_only(self):
        source = {'doc_code': 'DD-01', 'page': 2, 'bbox': [0.3, 0.3, 0.4, 0.4]}
        document, _ = self.make_document('200', edited=True, source=source)
        decision = field_decisions(document)['amount']
        self.assertEqual(decision['source'], source)
        self.assertEqual(decision['evidence_refs'], [])

    def test_human_confirmation_of_original_value_keeps_original_source(self):
        document, source = self.make_document()
        with patch('app.business_review.verifications.effective_statuses', return_value={'amount': 'confirmed'}):
            decision = field_decisions(document)['amount']
        self.assertEqual(decision['value_origin'], 'human')
        self.assertEqual(decision['source'], source)
        self.assertEqual(decision['evidence_refs'][0]['text'], '100')

    def test_machine_value_keeps_original_source(self):
        document, source = self.make_document()
        decision = field_decisions(document)['amount']
        self.assertEqual(decision['working_value'], '100')
        self.assertNotEqual(decision['value_origin'], 'human')
        self.assertEqual(decision['source'], source)
        self.assertEqual(decision['evidence_refs'][0]['text'], '100')


if __name__ == '__main__':
    unittest.main()
