"""Regression for run22: saved manual links must remain the comparison boundary."""
import copy
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from app.business_review.associations import update_receipt
from app.business_review.transaction_groups import resolve_groups, scope_findings
from app.business_review.service import _finding
from app.business_review.c1 import C1Client
from app.business_review.c1_rule_review import review_rules
from app.rule_engine.rules_v2 import R28S02_AmountChainOrder
from app.rule_engine.runner import build_bundle
from tests.test_transaction_groups import task, output, edge, doc


class MakerAssociationScopeTests(unittest.TestCase):
    def saved_task(self):
        t = task()
        t.association_confirmation_required = True
        for d in t.documents:
            d.pdf_file = f'originals/{d.doc_code}.pdf'
        with patch('app.assistant_business.run_business_analysis', return_value=output(t)):
            receipt = resolve_groups(t, run_models=True)
        t.association_data = {'status': 'awaiting_confirmation', 'receipt': receipt,
                              'input_basis': receipt['input_basis']}
        # As in the real case, payment 1 selects the second contract/invoice pair.
        t.association_data = update_receipt(t, [
            NS(payment_doc_id=1, material_doc_ids=[5, 6]),
            NS(payment_doc_id=4, material_doc_ids=[2, 3]),
        ], 1, confirm=True)
        return t

    def test_working_value_refresh_keeps_manual_scope_and_real_amount_conflict(self):
        t = self.saved_task()
        t.documents[0].fields['amount'] = '300000'
        t.documents[4].fields.update(amount='300000', currency='CNY')
        t.documents[5].fields.update(amount='350000', currency='CNY')
        before = copy.deepcopy(t.association_data)
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('must not re-associate')):
            receipt = resolve_groups(t, run_models=True)
        self.assertEqual(t.association_data, before)
        self.assertTrue(all(g['association_source'] == 'maker' for g in receipt['groups']))
        finding = _finding(R28S02_AmountChainOrder().evaluate(build_bundle(t.documents)))
        scoped = scope_findings(t, [finding], receipt)
        first = next(f for f in scoped if f['transaction_scope']['payment_doc_id'] == 1)
        self.assertEqual(set(first['document_ids']), {1, 5, 6})
        # Correct grouping must expose the 300k vs 350k problem, not pass it.
        self.assertEqual(first['raw_status'], 'fail')
        self.assertIn('300,000.00', first['why'])
        self.assertIn('350,000.00', first['why'])
        self.assertEqual(first['transaction_scope']['association_state'], 'working')

    def test_old_ai_doubts_do_not_expand_a_manual_comparison(self):
        t = self.saved_task()
        group = t.association_data['receipt']['groups'][0]
        group['unmatched_references'] = ['old unresolved reference']
        group['invalid_relations'] = [{'error': 'old model diagnostic'}]
        group['relations'].append(edge('payment_contract', 1, 2, 'uncertain'))
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('unexpected AI')):
            receipt = resolve_groups(t, run_models=True)
        finding = _finding(R28S02_AmountChainOrder().evaluate(build_bundle(t.documents)))
        first = scope_findings(t, [finding], receipt)[0]
        self.assertEqual(set(first['document_ids']), {1, 5, 6})

    def test_saved_choice_is_preserved_without_changing_confirmation_state(self):
        for state in ('awaiting_confirmation', 'confirmed', 'saved', 'reviewing'):
            with self.subTest(state=state):
                t = self.saved_task()
                t.association_data['status'] = state
                t.documents[0].fields['amount'] = 'changed working value'
                with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('unexpected AI')):
                    receipt = resolve_groups(t, run_models=True)
                self.assertEqual(t.association_data['status'], state)
                self.assertTrue(all(g.get('association_source') == 'maker' for g in receipt['groups']))

    def test_unrelated_new_material_does_not_join_a_manual_group(self):
        t = self.saved_task()
        t.documents.append(doc(7, 'COMMERCIAL_CONTRACT', amount='200000', payee_account='other-account'))
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('unexpected AI')):
            receipt = resolve_groups(t, run_models=True)
        finding = _finding(R28S02_AmountChainOrder().evaluate(build_bundle(t.documents)))
        first = scope_findings(t, [finding], receipt)[0]
        self.assertEqual(set(first['document_ids']), {1, 5, 6})
        self.assertIn(7, receipt['unassigned_document_ids'])

    def test_replaced_original_invalidates_only_affected_manual_group(self):
        t = self.saved_task()
        t.documents[4].pdf_file = 'replacement/new-contract.pdf'
        with patch('app.assistant_business.run_business_analysis', return_value=output(t)) as ai:
            receipt = resolve_groups(t, run_models=True)
        ai.assert_called_once()
        by_id = {g['payment_doc_id']: g for g in receipt['groups']}
        self.assertNotEqual(by_id[1].get('association_source'), 'maker')
        self.assertEqual(by_id[4]['association_source'], 'maker')
        self.assertEqual({e['to_doc_id'] for e in by_id[4]['relations']}, {2, 3})

    def test_deleted_original_is_not_kept_as_a_manual_endpoint(self):
        t = self.saved_task()
        t.documents = [d for d in t.documents if d.id != 5]
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('no model for offline read')):
            receipt = resolve_groups(t, run_models=False)
        by_id = {g['payment_doc_id']: g for g in receipt['groups']}
        self.assertNotEqual(by_id[1].get('association_source'), 'maker')
        self.assertEqual(by_id[4]['association_source'], 'maker')

    def test_legacy_manual_selection_survives_derived_basis_change(self):
        t = self.saved_task()
        for group in t.association_data['receipt']['groups']:
            group.pop('maker_material_basis')
        t.documents[0].fields['amount'] = '300000'
        # Real old receipts can retain this marker after a field refresh. It
        # does not prove that the uploaded PDF was replaced.
        t.association_data['pending_review_changes'] = {'doc_codes': [t.documents[0].doc_code]}
        with patch('app.assistant_business.run_business_analysis', side_effect=AssertionError('unexpected AI')):
            receipt = resolve_groups(t, run_models=True)
        self.assertTrue(all(g.get('association_source') == 'maker' for g in receipt['groups']))
        self.assertTrue(all(g.get('maker_material_basis') for g in receipt['groups']))

    def test_legacy_choice_uses_same_selection_originals_from_last_review(self):
        t = self.saved_task()
        previous = NS(id=22, decision_model={'transaction_groups': copy.deepcopy(t.association_data['receipt'])})
        for group in t.association_data['receipt']['groups']:
            group.pop('maker_material_basis')
        t.documents[4].pdf_file = 'replacement/changed-contract.pdf'
        receipt = resolve_groups(t, run_models=False, previous_run=previous)
        by_id = {g['payment_doc_id']: g for g in receipt['groups']}
        self.assertNotEqual(by_id[1].get('association_source'), 'maker')
        self.assertEqual(by_id[4]['association_source'], 'maker')

    def test_legacy_choice_does_not_restore_a_different_old_selection(self):
        t = self.saved_task()
        old = copy.deepcopy(t.association_data['receipt'])
        old['groups'][0]['relations'] = [edge('payment_contract', 1, 2)]
        old['groups'][0]['maker_material_basis'] = []
        for group in t.association_data['receipt']['groups']:
            group.pop('maker_material_basis')
        receipt = resolve_groups(t, run_models=False, previous_run=NS(id=22, decision_model={'transaction_groups': old}))
        first = receipt['groups'][0]
        self.assertEqual(first['association_source'], 'maker')
        self.assertEqual({e['to_doc_id'] for e in first['relations']}, {5, 6})

    def test_normal_c1_request_respects_maker_scope_after_working_value_refresh(self):
        t = self.saved_task()
        t.documents[0].fields['amount'] = '300000'
        receipt = resolve_groups(t, run_models=False)
        finding = _finding(R28S02_AmountChainOrder().evaluate(build_bundle(t.documents)))
        scoped = scope_findings(t, [finding], receipt)
        captured = []

        def capture(operation, payload, *, model):
            captured.append(copy.deepcopy(payload))
            return {'items': [{'id': item['id'], 'status': 'needs_review',
                               'reason': 'offline capture only'} for item in payload['items']]}

        with patch('app.business_review.c1.run_business_analysis', side_effect=capture), \
                patch('app.business_review.c1_evidence.authorized_source_context', return_value={}):
            review_rules(t, scoped, C1Client())
        first = next(payload for payload in captured if payload['transaction_scope']['payment_doc_id'] == 1)
        self.assertEqual(set(first['visible_document_codes']), {t.documents[4].doc_code, t.documents[5].doc_code})
        self.assertEqual(set(first['transaction_scope']['document_ids']), {1, 5, 6})
        self.assertEqual(first['transaction_scope']['association_source'], 'maker')
        combined = '\n'.join(item['definition'] for item in first['items'])
        self.assertIn('人工', combined)
        self.assertNotIn('关系为AI工作推断', combined)
        self.assertIn('不得用于本组金额', first['transaction_scope']['instruction'])
