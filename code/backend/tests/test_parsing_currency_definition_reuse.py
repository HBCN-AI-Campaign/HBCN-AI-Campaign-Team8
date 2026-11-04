"""The currency reading correction invalidates legacy answers only on its fields."""
from copy import deepcopy
import unittest

from app.parsing.pipeline import field_resolution_definitions, has_field_resolution, resolve_parse_fields


class CurrencyDefinitionReuseTests(unittest.TestCase):
    def test_payment_date_revision_rejects_legacy_guess_and_reuses_new_source_decision(self):
        from app.parsing.pipeline import _field_resolution_basis
        definitions = field_resolution_definitions('PAYMENT_INSTRUCTION')
        document = dict(doc_code='PI', type_code='PAYMENT_INSTRUCTION', source_sha256='source')
        for key in ('application_date', 'debit_date'):
            field = dict(key=key, ai_resolution={'value': '2026-01-02'}, candidates=[])
            self.assertFalse(has_field_resolution(field, definitions[key], document))
            field['ai_resolution'] = {'value': '01/02/2026', 'verification_status': 'needs_review'}
            field['ai_resolution_basis'] = _field_resolution_basis(document, field, definitions[key])
            self.assertTrue(has_field_resolution(field, definitions[key], document))
        self.assertTrue(has_field_resolution(dict(key='payment_date', ai_resolution={'value': None}),
            definitions['payment_date'], document))

    def test_legacy_currency_answers_reenter_sdk_without_the_old_working_value(self):
        definitions = field_resolution_definitions('FACILITY_LETTER')
        fields = []
        for key in definitions:
            value = ['USD'] if key == 'allowed_currencies' else 'old answer'
            fields.append(dict(key=key, value=value, effective_value=value, value_origin='ai',
                ai_resolution=dict(value=value, reason='OLD_REASON'), ai_resolution_applied=True,
                status='accepted', candidates=[], issues=[]))
        document = dict(doc_code='FOL', type_code='FACILITY_LETTER', fields=fields)
        original = deepcopy(document)
        calls = []

        def run(operation, payload):
            calls.append(deepcopy(payload))
            return {'items': [], 'model_trace': []}

        resolve_parse_fields({'documents': [document]}, runner=run)
        self.assertEqual(len(calls), 1)
        items = {item['definition']['key']: item for item in calls[0]['items']}
        self.assertTrue({'allowed_currencies', 'utilization_currency'} <= items.keys())
        self.assertNotIn('facility_amount', items)
        for key in ('allowed_currencies', 'utilization_currency'):
            self.assertIsNone(items[key]['current_value'])
            source = next(f for f in calls[0]['documents'][0]['fields'] if f['key'] == key)
            self.assertIsNone(source['value'])
            self.assertNotIn('ai_resolution', source)
        self.assertEqual(document, original)

    def test_new_answer_reuses_its_basis_and_other_legacy_fields_still_reuse(self):
        from app.parsing.pipeline import _field_resolution_basis
        definitions = field_resolution_definitions('FACILITY_LETTER')
        document = dict(doc_code='FOL', type_code='FACILITY_LETTER', source_sha256='source')
        for key in ('allowed_currencies', 'utilization_currency'):
            field = dict(key=key, ai_resolution={'value': None}, candidates=[])
            self.assertFalse(has_field_resolution(field, definitions[key], document))
            field['ai_resolution_basis'] = _field_resolution_basis(document, field, definitions[key])
            self.assertTrue(has_field_resolution(field, definitions[key], document))
        self.assertTrue(has_field_resolution(dict(key='facility_amount', ai_resolution={'value': None}),
            definitions['facility_amount'], document))
