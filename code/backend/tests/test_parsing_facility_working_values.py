"""Offline DTO regressions for SDK working collections and receipt provenance."""
from copy import deepcopy
import unittest

from app.parsing.facility import _rows, analyze_facility, verified_dtos
from tests.test_parsing_facility import as_verified, at, documents, row, selection


def adopt(field, values, state='needs_review'):
    decision = dict(value=deepcopy(values), verification_status=state, value_origin='ai',
                    reason='Synthetic SDK decision', reminder='Synthetic review reminder',
                    evidence_refs=[dict(doc_code='FOL-01', page=8, bbox=None, text='Synthetic evidence')])
    field.update(value=deepcopy(values), effective_value=deepcopy(values), status='accepted',
                 value_origin='ai', ai_resolution_applied=True, ai_resolution=decision,
                 verification_status=state, reason=decision['reason'], reminder=decision['reminder'],
                 evidence_refs=deepcopy(decision['evidence_refs']), source=None)


class FacilityWorkingValuesTests(unittest.TestCase):
    def test_association_and_amount_use_current_sdk_values_with_review_state(self):
        docs = documents()
        old_id = analyze_facility(docs)['allocations'][0]['id']
        for field in docs[0]['fields'][:3]:
            field['row_results'][0].update(status='needs_review', issues=['LOW_OCR_SCORE'])
        adopt(at(docs, 'FOL-01', 'borrowers'), [dict(name='Beta Ltd.', short_name='BETA')])
        adopt(at(docs, 'FOL-01', 'borrower_allocations'), [dict(borrower_name='BETA',
            facility_name='Revolving Loan', amount='200.00', currency='USD')])
        adopt(at(docs, 'FOL-01', 'facility_limits'), [dict(facility_name='Revolving Loan',
            amount='150.00', currency='USD')])
        at(docs, 'DD-01', 'borrower')['value'] = 'Beta Ltd.'
        before = deepcopy(docs)
        context = analyze_facility(docs)
        self.assertEqual(context['association_method'], 'exact_registered_name')
        self.assertEqual(context['borrowers'][0]['value']['name'], 'Beta Ltd.')
        self.assertEqual(context['nominal_limit']['amount'], '200.00')
        self.assertEqual(context['comparison'], 'exceeds_nominal_limit')
        self.assertIn('ALLOCATION_EXCEEDS_GROUP', {i['code'] for i in context['issues']})
        self.assertIn('FACILITY_WORKING_VALUES_UNVERIFIED', {i['code'] for i in context['issues']})
        self.assertEqual(context['status'], 'needs_review')
        allocation = context['allocations'][0]
        self.assertNotEqual(allocation['id'], old_id)
        self.assertEqual(allocation['verification_status'], 'needs_review')
        self.assertEqual(allocation['value_origin'], 'ai')
        self.assertNotEqual(allocation['status'], 'confirmed')
        self.assertEqual(allocation['reminder'], 'Synthetic review reminder')
        self.assertIsNone(allocation['evidence_refs'][0]['bbox'])
        self.assertEqual(allocation['cells'], {})
        self.assertEqual(docs, before)

    def test_reordered_removed_and_new_rows_do_not_reuse_cells_by_index(self):
        docs = documents(); field = at(docs, 'FOL-01', 'borrowers')
        first = field['row_results'][0]
        second = row(dict(name='Beta Ltd.'), page=6)
        second.update(status='needs_review', issues=['LOW_OCR_SCORE'])
        field['row_results'].append(second)
        adopt(field, [deepcopy(second['value']), dict(name='New Ltd.')])
        before = deepcopy(field)
        projected = _rows(docs[0], 'borrowers')
        self.assertEqual([r['value']['name'] for r in projected], ['Beta Ltd.', 'New Ltd.'])
        self.assertEqual(projected[0]['cells'], second['cells'])
        self.assertEqual(projected[0]['issues'], ['LOW_OCR_SCORE'])
        self.assertEqual(projected[1]['cells'], {})
        self.assertEqual(field, before)
        self.assertEqual(field['row_results'][0], first)
        projected[0]['cells'].clear()
        projected[0]['evidence_refs'].clear()
        self.assertEqual(field, before)

    def test_sdk_collection_with_no_old_rows_is_consumed(self):
        docs = documents(); field = at(docs, 'FOL-01', 'borrowers')
        field['row_results'] = []
        adopt(field, [dict(name='Only SDK Ltd.')])
        self.assertEqual(_rows(docs[0], 'borrowers')[0]['value'], dict(name='Only SDK Ltd.'))

    def test_empty_or_null_sdk_collection_does_not_resurrect_old_rows(self):
        for value in ([], None):
            with self.subTest(value=value):
                docs = documents(); adopt(at(docs, 'FOL-01', 'borrowers'), value)
                self.assertEqual(_rows(docs[0], 'borrowers'), [])
                self.assertIsNone(analyze_facility(docs)['selected_borrower_id'])

    def test_mismatched_sdk_or_effective_version_does_not_restore_old_candidates(self):
        for target in ('value', 'effective_value'):
            with self.subTest(target=target):
                docs = documents(); field = at(docs, 'FOL-01', 'borrowers')
                adopt(field, [dict(name='SDK Ltd.')])
                field[target] = [dict(name='Different version Ltd.')]
                self.assertEqual(_rows(docs[0], 'borrowers'), [])
                self.assertIsNone(analyze_facility(docs)['selected_borrower_id'])

    def test_unapplied_sdk_suggestion_does_not_replace_machine_rows(self):
        docs = documents(); field = at(docs, 'FOL-01', 'borrowers')
        original = deepcopy(field['row_results'][0]['value'])
        adopt(field, [dict(name='Unapplied Ltd.')]); field['ai_resolution_applied'] = False
        self.assertEqual(_rows(docs[0], 'borrowers')[0]['value'], original)

    def test_current_verified_dto_and_unconfirmed_edit_use_different_versions(self):
        docs = documents(); adopt(at(docs, 'FOL-01', 'borrowers'), [dict(name='SDK Ltd.')])
        stored = as_verified(docs)
        self.assertEqual(_rows(verified_dtos(stored)[0], 'borrowers')[0]['value']['name'], 'SDK Ltd.')
        stored[0].fields['borrowers'] = [dict(name='Unsaved edit Ltd.')]
        self.assertEqual(_rows(verified_dtos(stored)[0], 'borrowers'), [])

    def test_human_confirmation_remains_distinct_and_does_not_inherit_sdk_cells(self):
        docs = documents(); field = at(docs, 'FOL-01', 'borrowers')
        adopt(field, [dict(name='SDK Ltd.')])
        field.update(status='confirmed', value=[dict(name='Human Ltd.')])
        projected = _rows(docs[0], 'borrowers')[0]
        self.assertEqual(projected['value'], dict(name='Human Ltd.'))
        self.assertEqual(projected['status'], 'confirmed')
        self.assertNotIn('value_origin', projected)
        self.assertEqual(projected['cells'], {})

    def test_missing_drawdown_borrower_does_not_select_a_group_company(self):
        docs = documents(); field = at(docs, 'FOL-01', 'borrowers')
        adopt(field, [dict(name=f'Company {i}') for i in range(14)])
        at(docs, 'DD-01', 'borrower').update(value=None, status='needs_review')
        context = analyze_facility(docs)
        self.assertIsNone(context['selected_borrower_id'])
        self.assertIsNone(context['selected_allocation_id'])
        self.assertIsNone(context['request']['borrower']['value'])
        self.assertIn('DRAWDOWN_BORROWER_UNRESOLVED', {i['code'] for i in context['issues']})

    def test_changed_sdk_collection_invalidates_previous_manual_selection(self):
        docs = documents(); old_selection = selection(analyze_facility(docs))
        adopt(at(docs, 'FOL-01', 'borrower_allocations'), [dict(borrower_name='ALPHA',
            facility_name='Revolving Loan', amount='200.00', currency='USD')])
        with self.assertRaisesRegex(ValueError, '已失效'):
            analyze_facility(docs, old_selection)

    def test_verified_ai_values_are_usable_without_becoming_human_confirmed(self):
        docs = documents()
        for field in docs[0]['fields'][:3]:adopt(field, field['value'], state='verified')
        context = analyze_facility(docs)
        self.assertEqual(context['status'], 'ready')
        self.assertEqual(context['association_method'], 'exact_registered_name')
        self.assertEqual(context['allocations'][0]['verification_status'], 'verified')
        self.assertEqual(context['allocations'][0]['value_origin'], 'ai')
        self.assertEqual(context['allocations'][0]['status'], 'accepted')

    def test_terms_use_current_collection_without_rewriting_its_shape(self):
        docs = documents()
        field = dict(key='facility_terms', status='accepted',
                     row_results=[row(dict(facility_name='Old', clause_heading='Purpose', clause_text='Old text'))])
        docs[0]['fields'].append(field)
        working = [dict(facility_name='Revolving Loan', purpose='SDK working summary', page=[28, 29])]
        adopt(field, working)
        before = deepcopy(field)
        self.assertEqual([r['value'] for r in _rows(docs[0], 'facility_terms')], working)
        self.assertEqual(_rows(docs[0], 'facility_terms')[0]['cells'], {})
        self.assertEqual(field, before)


if __name__ == '__main__':unittest.main()
