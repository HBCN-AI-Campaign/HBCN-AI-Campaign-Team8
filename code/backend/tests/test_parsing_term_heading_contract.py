"""Offline SDK request wiring; synthetic replies do not establish model fidelity."""
from copy import deepcopy
import unittest

from app.parsing.pipeline import resolve_parse_fields
from app.parsing.records import row_schema
from app.parsing.registry import FIELDS
from app.parsing.structured import STRUCTURED_FIELDS


def request_document(code, type_code, keys):
    return dict(doc_code=code, type_code=type_code, source_sha256='a' * 64,
        fields=[dict(key=key, value=None, data_type='rows' if type_code == 'FACILITY_LETTER' else 'text',
                     status='needs_review', issues=[], candidates=[], row_results=[])
                for key in keys],
        source_text_pages=[dict(page=2, text='Purpose\n(i) Working capital.\n(ii) Subject to agreement.')])


def response(payload, rows):
    return dict(items=[dict(id=item['id'],
        value=deepcopy(rows) if item['definition']['key'] == 'facility_terms' else None,
        value_origin='ai', verification_status='needs_review', confidence=None,
        reason='Synthetic response for transport verification.', reminder=['Not independently verified.'],
        evidence_refs=[]) for item in payload['items']], model_trace=[])


class TermHeadingContractTests(unittest.TestCase):
    def test_heading_guidance_reaches_runner_without_changing_schema_or_sibling_definitions(self):
        document = request_document('FOL-01', 'FACILITY_LETTER',
            ['facility_terms', 'borrowers', 'facility_limits', 'borrower_allocations'])
        original = dict(parse_run_id='synthetic-heading', documents=[document])
        before = deepcopy(original)
        # Repeated real parent headings are valid working rows, not instructions
        # to merge conditions or manufacture distinct headings for array entries.
        rows = [dict(facility_name='Loan A', clause_heading='Purpose', clause_text=text)
                for text in ['(i) Working capital.', '(ii) Subject to agreement.']]
        captured = []
        def runner(operation, payload):
            self.assertEqual(operation, 'field_resolution')
            captured.append(deepcopy(payload))
            return response(payload, rows)
        result = resolve_parse_fields(original, runner=runner)

        self.assertEqual(len(captured), 1)
        payload = captured[0]
        definitions = {item['definition']['key']: item['definition'] for item in payload['items']}
        note = definitions['facility_terms']['note']
        # Check the column guidance is present, without freezing whole prompt
        # wording or pretending a string assertion can score model semantics.
        for marker in ('clause_heading', 'clause_text', 'reason', 'reminder'):
            self.assertIn(marker, note)
        self.assertEqual(definitions['facility_terms']['row_schema'], row_schema('facility_terms'))
        self.assertEqual(set(definitions['facility_terms']['row_schema']['properties']),
                         {'facility_name', 'clause_heading', 'clause_text'})
        for definition in STRUCTURED_FIELDS:
            expected = dict(deepcopy(definition), data_type='rows', row_schema=row_schema(definition['key']))
            self.assertEqual(definitions[definition['key']], expected)
        self.assertEqual(payload['source_scope'], dict(doc_code='FOL-01', source_sha256='a' * 64))
        self.assertEqual(payload['parse_run_id'], before['parse_run_id'])
        sent_document = payload['documents'][0]
        self.assertEqual({k: v for k, v in sent_document.items() if k != 'fields'},
                         {k: v for k, v in before['documents'][0].items() if k != 'fields'})
        sent_fields = {f['key']: f for f in sent_document['fields']}
        for field in before['documents'][0]['fields']:
            self.assertEqual(sent_fields[field['key']], field)
        self.assertEqual(original, before)
        field = next(f for f in result['documents'][0]['fields'] if f['key'] == 'facility_terms')
        self.assertEqual(field['value'], rows)
        self.assertEqual(field['verification_status'], 'needs_review')

    def test_runner_mutation_cannot_pollute_input_registry_or_next_document(self):
        original = dict(documents=[
            request_document('FOL-01', 'FACILITY_LETTER', ['facility_terms']),
            request_document('PAY-01', 'PAYMENT_INSTRUCTION', ['payee'])])
        before = deepcopy(original)
        registry_before, structures_before = deepcopy(FIELDS), deepcopy(STRUCTURED_FIELDS)
        captured = []
        def runner(operation, payload):
            captured.append(deepcopy(payload))
            answer = response(payload, [])
            for item in payload['items']:
                item['definition']['note'] = 'Mutated runner-local copy'
                item['definition'].get('row_schema', {}).clear()
            payload['documents'][0]['fields'].clear()
            payload['documents'][0]['source_text_pages'].clear()
            return answer
        result = resolve_parse_fields(original, runner=runner)

        self.assertEqual([p['source_scope']['doc_code'] for p in captured], ['FOL-01', 'PAY-01'])
        payee = next(item['definition'] for item in captured[1]['items']
                     if item['definition']['key'] == 'payee')
        self.assertEqual(payee, next(d for d in registry_before['PAYMENT_INSTRUCTION'] if d['key'] == 'payee'))
        self.assertNotIn('row_schema', payee)
        self.assertEqual(original, before)
        self.assertEqual(FIELDS, registry_before)
        self.assertEqual(STRUCTURED_FIELDS, structures_before)
        self.assertEqual([d['source_text_pages'] for d in result['documents']],
                         [d['source_text_pages'] for d in before['documents']])


if __name__ == '__main__':
    unittest.main()
