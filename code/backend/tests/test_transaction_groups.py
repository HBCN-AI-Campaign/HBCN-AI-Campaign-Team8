"""Isolated fixtures: graph consumption and scopes, never business gold data."""
import copy
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from app.business_review.transaction_groups import association_payload, document_summary, resolve_groups, scope_findings
from app.business_review.verifications import field_decisions, effective_rule_projection
from app.business_review.c1 import Question, review_batches
from app.business_review.service import _finding, evaluate_review
from app.rule_engine.runner import build_bundle
from app.rule_engine.rules_v2 import R20S01_ContractNoCrossMatch, R17S01_PaymentTotalGteDrawdownSameCurrency


def doc(identity, kind, **fields):
    return NS(id=identity, doc_code=f'{kind}-{identity}', type_code=kind, fields=fields,
              pdf_file=None, field_sources={}, field_verifications=[])


def task():
    return NS(id=99, task_code='isolated-fixture', borrower='Buyer',
              drawdown_currency='CNY', drawdown_amount='200', documents=[
        doc(1, 'PAYMENT_INSTRUCTION', amount='100', currency='CNY'),
        doc(2, 'COMMERCIAL_CONTRACT', contract_no='A'),
        doc(3, 'PROFORMA_INVOICE', contract_no='A'),
        doc(4, 'PAYMENT_INSTRUCTION', amount='100', currency='CNY'),
        doc(5, 'COMMERCIAL_CONTRACT', contract_no='B'),
        doc(6, 'PROFORMA_INVOICE', contract_no='B')])


def edge(kind, left, right, state='supported'):
    return dict(kind=kind, from_doc_id=left, to_doc_id=right,
                association_status=state, reason='synthetic relationship', evidence_refs=[])


def output(t, overrides=None):
    values = {1: [edge('payment_contract', 1, 2), edge('material_contract', 3, 2)],
              4: [edge('payment_contract', 4, 5), edge('material_contract', 6, 5)]}
    values.update(overrides or {})
    return {'items': [dict(id=d.doc_code, value={'relations': values[d.id], 'unmatched_references': []},
                 verification_status='needs_review', reason='synthetic inference')
            for d in t.documents if d.type_code == 'PAYMENT_INSTRUCTION']}


def findings(t):
    result = R20S01_ContractNoCrossMatch().evaluate(build_bundle(t.documents))
    return [_finding(result)]


class TransactionGroupsTests(unittest.TestCase):
    def test_visual_observations_reach_association_without_replacing_ocr(self):
        t = task()
        pi = t.documents[0]
        pi.fields['_parsing'] = {'source_sha256': 'a' * 64,
            'visual_observations': [{'text': 'receipt marker'}]}
        observation = {'label': 'reference', 'text': 'visible mark', 'page': 1,
            'visual_state': 'selected', 'reason': 'image observation',
            'source_sha256': 'a' * 64, 'image_sha256': 'b' * 64,
            'source_kind': 'model_visual_observation', 'method': 'vision_image',
            'text_origin': 'model_transcription'}
        context = {'source_sha256': 'a' * 64, 'visual_observations': [observation],
            'pages': [{'page': 1, 'text': 'full page not needed in association'}]}
        before = copy.deepcopy(pi.fields)
        with patch('app.business_review.c1_evidence.authorized_source_context', return_value=context):
            summary = document_summary(pi)
        self.assertEqual(summary['source_context'], {
            'source_sha256': 'a' * 64, 'visual_observations': [observation]})
        self.assertEqual(summary['source_catalog'], [])
        self.assertEqual(pi.fields, before)
        summary['source_context']['visual_observations'][0]['text'] = 'changed'
        self.assertEqual(context['visual_observations'][0]['text'], 'visible mark')
        with patch('app.business_review.c1_evidence.authorized_source_context') as source:
            self.assertNotIn('source_context', document_summary(t.documents[1]))
        source.assert_not_called()

    def test_observation_change_invalidates_reuse_and_preserves_model_source(self):
        t = task()
        pi = t.documents[0]
        pi.fields['_parsing'] = {'visual_observations': [{'text': 'receipt marker'}]}
        observation = {'label': 'reference', 'text': 'visible mark', 'page': 1,
            'visual_state': 'selected', 'source_sha256': 'a' * 64,
            'image_sha256': 'b' * 64, 'method': 'vision_image',
            'source_kind': 'model_visual_observation', 'text_origin': 'model_transcription'}
        context = {'source_sha256': 'a' * 64, 'visual_observations': [observation]}
        answer = output(t)
        answer['items'][0]['value']['relations'][0]['evidence_refs'] = [{
            'doc_code': pi.doc_code, 'page': 1, 'text': 'visible mark',
            'source_kind': 'model_visual_observation'}]
        with patch('app.business_review.c1_evidence.authorized_source_context', return_value=context), \
                patch('app.assistant_business.run_business_analysis', return_value=answer):
            receipt = resolve_groups(t, run_models=True)
        ref = receipt['groups'][0]['relations'][0]['evidence_refs'][0]
        self.assertEqual(ref['source_kind'], 'model_visual_observation')
        self.assertEqual(ref['verification_scope'], 'model_observation_record')
        self.assertEqual(receipt['groups'][0]['relations'][0]['association_status'], 'supported')
        old = NS(id=7, decision_model={'transaction_groups': receipt})
        with patch('app.business_review.c1_evidence.authorized_source_context', return_value=context), \
                patch('app.assistant_business.run_business_analysis') as sdk:
            self.assertEqual(resolve_groups(t, run_models=False, previous_run=old)['reused_from_run_id'], 7)
            observation['visual_state'] = 'ambiguous'
            changed = resolve_groups(t, run_models=False, previous_run=old)
            self.assertEqual(changed['execution_status'], 'not_run')
            self.assertNotEqual(changed['input_basis'], receipt['input_basis'])
        sdk.assert_not_called()

    def test_legacy_schema_recovery_preserves_status_unknowns_and_maker_choices(self):
        from app.business_review.transaction_groups import restore_legacy_relation_ids
        t = task(); documents = [document_summary(d) for d in t.documents]
        raw = edge('payment_contract', t.documents[0].doc_code, t.documents[1].doc_code)
        uncertain = edge('payment_support', t.documents[0].doc_code, t.documents[2].doc_code, 'uncertain')
        rejected = [dict(error='invalid_relation_schema', raw_relation=item) for item in
                    [raw, uncertain, edge('payment_contract', 'foreign', t.documents[1].doc_code),
                     edge('payment_contract', t.documents[0].doc_code, t.documents[2].doc_code)]]
        receipt = dict(groups=[dict(payment_doc_id=1, relations=[], invalid_relations=rejected)])
        original = copy.deepcopy(receipt)
        restored = restore_legacy_relation_ids(receipt, documents)
        self.assertEqual(len(restored['groups'][0]['relations']), 2)
        self.assertEqual(restored['groups'][0]['relations'][1]['association_status'], 'uncertain')
        self.assertEqual(restored['unassigned_document_ids'], [3, 5, 6])
        self.assertEqual(restored['groups'][0]['invalid_relations'], rejected)
        self.assertEqual(restore_legacy_relation_ids(restored, documents), restored)
        self.assertEqual(receipt, original)
        receipt['groups'][0]['association_source'] = 'maker'
        self.assertEqual(restore_legacy_relation_ids(receipt, documents)['groups'][0]['relations'], [])

    def test_exact_authorized_document_codes_keep_relation_semantics_and_audit(self):
        t = task(); answer = output(t)
        original = answer['items'][0]['value']['relations'][0]
        original.update(from_doc_id=t.documents[0].doc_code, to_doc_id=t.documents[1].doc_code)
        before = copy.deepcopy(original)
        with patch('app.assistant_business.run_business_analysis', return_value=answer):
            receipt = resolve_groups(t, run_models=True)
        group = receipt['groups'][0]
        self.assertEqual(group['relations'][0], {**before, 'from_doc_id': 1, 'to_doc_id': 2})
        self.assertEqual(group['relation_identity_resolutions'][0]['raw_relation'], before)
        self.assertEqual(receipt['execution_status'], 'completed')
        self.assertEqual(scope_findings(t, findings(t), receipt)[0]['document_ids'], [1, 2, 3])
        self.assertEqual(original, before)

    def test_unknown_ambiguous_and_numeric_string_identities_are_not_guessed(self):
        from app.business_review.transaction_groups import _relation_document_ids, Relation
        documents = [{'doc_id': 1, 'doc_code': 'PI'}, {'doc_id': 2, 'doc_code': 'CONTRACT'}]
        for identity, catalog in [('foreign', documents), ('1', documents),
                ('PI', documents + [{'doc_id': 3, 'doc_code': 'PI'}])]:
            with self.subTest(identity=identity):
                normalized, _ = _relation_document_ids(edge('payment_contract', identity, 2), catalog)
                with self.assertRaises(ValueError):
                    Relation.model_validate(normalized)

    def test_code_identity_resolution_preserves_endpoint_role_and_source_checks(self):
        t = task(); answer = output(t)
        answer['items'][0]['value']['relations'] += [
            edge('payment_contract', t.documents[0].doc_code, t.documents[2].doc_code),
            {**edge('payment_support', t.documents[0].doc_code, t.documents[2].doc_code),
                'evidence_refs': [{'doc_code': 'foreign', 'text': 'fixture'}]}]
        with patch('app.assistant_business.run_business_analysis', return_value=answer):
            receipt = resolve_groups(t, run_models=True)
        self.assertEqual(len(receipt['groups'][0]['relations']), 2)
        self.assertEqual([r['error'] for r in receipt['groups'][0]['invalid_relations']],
                         ['invalid_relation_endpoint', 'invalid_relation_source_document'])
        self.assertEqual(receipt['execution_status'], 'incomplete')

    def test_current_decision_and_projection_travel_beside_machine_evidence(self):
        d = doc(1, 'PAYMENT_INSTRUCTION', contract_no='edited',
            _field_edits=[{'field_key': 'contract_no'}],
            _parsing={'fields': {'contract_no': {'final_value': 'old', 'machine': {
                'value': 'old', 'verification_status': 'verified', 'method': 'sdk',
                'reason': 'synthetic machine reading', 'reminder': ['check original'],
                'issues': ['IDENTIFIER_SOURCE_INCOMPLETE']}}}},
            _rule_fields={'contract_no': {'value': 'old', 'source_field_keys': ['contract_no'],
                'status': 'verified', 'mapping_method': 'fixture', 'issues': []}})
        before = copy.deepcopy(d.fields)
        summary = document_summary(d)
        self.assertEqual(summary['fields']['contract_no'], 'edited')
        self.assertEqual(summary['field_decisions']['contract_no'], field_decisions(d)['contract_no'])
        self.assertEqual(summary['field_decisions']['contract_no']['verification_status'], 'needs_review')
        self.assertEqual(summary['field_decisions']['contract_no']['value_origin'], 'human')
        self.assertEqual(summary['_rule_fields']['contract_no'], effective_rule_projection(d)['contract_no'])
        self.assertEqual(summary['machine_evidence']['contract_no']['verification_status'], 'verified')
        summary['field_decisions']['contract_no']['issues'].append('LOCAL_ONLY')
        summary['_rule_fields']['contract_no']['issues'].append('LOCAL_ONLY')
        self.assertEqual(d.fields, before)

    def test_metadata_only_changes_invalidate_same_version_graph_reuse(self):
        baseline = task()
        baseline.documents[0].fields['_parsing'] = {'fields': {'amount': {'machine': {
            'value': '100', 'verification_status': 'verified', 'reason': 'synthetic reason',
            'reminder': ['synthetic reminder'], 'issues': [], 'method': 'sdk'}}}}
        baseline.documents[0].fields['_rule_fields'] = {'amount': {
            'value': '100', 'source_field_keys': ['amount'], 'status': 'verified',
            'mapping_method': 'fixture', 'reason': 'projection reason', 'issues': []}}
        with patch('app.assistant_business.run_business_analysis', return_value=output(baseline)):
            receipt = resolve_groups(baseline, run_models=True)
        previous = NS(id=8, decision_model={'transaction_groups': receipt})
        with patch('app.assistant_business.run_business_analysis') as sdk:
            self.assertEqual(resolve_groups(baseline, run_models=False, previous_run=previous)['reused_from_run_id'], 8)
            for layer, key, value in (
                ('decision', 'verification_status', 'needs_review'),
                ('decision', 'reason', 'new uncertainty'),
                ('decision', 'reminder', ['new reminder']),
                ('decision', 'issues', ['NEW_ISSUE']),
                ('projection', 'reason', 'new projection uncertainty'),
            ):
                with self.subTest(layer=layer, key=key):
                    changed = copy.deepcopy(baseline)
                    row = (changed.documents[0].fields['_parsing']['fields']['amount']['machine']
                           if layer == 'decision' else changed.documents[0].fields['_rule_fields']['amount'])
                    row[key] = value
                    result = resolve_groups(changed, run_models=False, previous_run=previous)
                    self.assertNotEqual(result['input_basis'], receipt['input_basis'])
                    self.assertEqual(result['execution_status'], 'not_run')
                    self.assertNotIn('reused_from_run_id', result)
        sdk.assert_not_called()

    def test_reverse_supported_edges_form_two_separate_working_groups(self):
        t = task()
        with patch('app.assistant_business.run_business_analysis', return_value=output(t)) as sdk:
            receipt = resolve_groups(t, run_models=True)
        sdk.assert_called_once_with('field_resolution', association_payload(t))
        rows = scope_findings(t, findings(t), receipt)
        self.assertEqual([r['document_ids'] for r in rows], [[1, 2, 3], [4, 5, 6]])
        self.assertEqual([r['raw_status'] for r in rows], ['pass', 'pass'])
        self.assertEqual(len({r['finding_id'] for r in rows}), 2)
        self.assertEqual(receipt['groups'][0]['source_verification'], 'not_independently_verified')
        self.assertEqual(receipt['unassigned_document_ids'], [])

    def test_uncertain_edges_do_not_become_supported_through_a_shared_material(self):
        t = task()
        with patch('app.assistant_business.run_business_analysis', return_value=output(t, {
            1: [edge('payment_contract', 1, 2, 'uncertain'), edge('material_contract', 3, 2)]})):
            receipt = resolve_groups(t, run_models=True)
        row = scope_findings(t, findings(t), receipt)[0]
        self.assertEqual(row['raw_status'], 'warn')
        self.assertEqual(row['transaction_scope']['association_state'], 'needs_review')
        self.assertIn(5, row['document_ids'])  # alternatives visible, never chosen by order
        self.assertEqual(receipt['unassigned_document_ids'], [2, 3])

    def test_bad_edge_does_not_erase_good_edges_and_foreign_source_is_retained_as_error(self):
        t = task(); answer = output(t)
        bad = edge('material_reference', 3, 6)
        bad['evidence_refs'] = [{'doc_code': 'foreign', 'text': 'fixture'}]
        answer['items'][0]['value']['relations'] += [bad, edge('material_contract', 3, 999)]
        with patch('app.assistant_business.run_business_analysis', return_value=answer):
            receipt = resolve_groups(t, run_models=True)
        self.assertEqual(len(receipt['groups'][0]['relations']), 2)
        self.assertEqual(len(receipt['groups'][0]['invalid_relations']), 2)
        self.assertEqual(receipt['execution_status'], 'incomplete')

    def test_material_reference_transports_a_real_graph_role_without_relabeling(self):
        t = task(); answer = output(t)
        answer['items'][0]['value']['relations'] = [edge('payment_support', 1, 3), edge('material_reference', 3, 2)]
        with patch('app.assistant_business.run_business_analysis', return_value=answer):
            receipt = resolve_groups(t, run_models=True)
        self.assertEqual(scope_findings(t, findings(t), receipt)[0]['document_ids'], [1, 2, 3])

    def test_no_model_without_prior_graph_never_reverts_to_first_contract(self):
        t = task()
        with patch('app.assistant_business.run_business_analysis') as sdk:
            receipt = resolve_groups(t, run_models=False)
        sdk.assert_not_called()
        self.assertEqual([r['raw_status'] for r in scope_findings(t, findings(t), receipt)], ['warn', 'warn'])
        self.assertEqual(receipt['unassigned_document_ids'], [2, 3, 5, 6])

    def test_no_payment_keeps_all_trade_materials_without_first_contract(self):
        t = task()
        t.documents = [d for d in t.documents if d.type_code != 'PAYMENT_INSTRUCTION']
        with patch('app.assistant_business.run_business_analysis') as sdk:
            receipt = resolve_groups(t, run_models=True)
        sdk.assert_not_called()
        row = scope_findings(t, findings(t), receipt)[0]
        self.assertEqual(row['raw_status'], 'warn')
        self.assertEqual(row['document_ids'], [2, 3, 5, 6])
        self.assertIsNone(row['transaction_scope']['payment_doc_id'])
        self.assertEqual(receipt['unassigned_document_ids'], [2, 3, 5, 6])

    def test_same_material_snapshot_reuses_graph_but_changed_value_does_not(self):
        t = task()
        with patch('app.assistant_business.run_business_analysis', return_value=output(t)):
            receipt = resolve_groups(t, run_models=True)
        old = NS(id=7, decision_model={'transaction_groups': receipt})
        with patch('app.assistant_business.run_business_analysis') as sdk:
            self.assertEqual(resolve_groups(t, run_models=False, previous_run=old)['reused_from_run_id'], 7)
            t.documents[0].fields['amount'] = '101'
            self.assertEqual(resolve_groups(t, run_models=False, previous_run=old)['execution_status'], 'not_run')
        sdk.assert_not_called()

    def test_two_scopes_do_not_share_c1_batch_or_duplicate_graph_per_rule(self):
        pending = [(Question(str(i), 'fixture'), {'rule_id': str(i),
            'source_definition': {'docs': ['COMMERCIAL_CONTRACT']},
            'transaction_scope': {'scope_id': f'pi:{i}', 'document_ids': [i]}}) for i in (1, 2)]
        batches = list(review_batches({}, pending))
        self.assertEqual(len(batches), 2)
        self.assertNotIn('transaction_scope', batches[0][1]['rules'][0])
        self.assertEqual(batches[0][1]['transaction_scope']['scope_id'], 'pi:1')

    def test_existing_decision_carrier_receives_graph_without_splitting_task_total(self):
        t = task(); answer = output(t)
        result = R17S01_PaymentTotalGteDrawdownSameCurrency().evaluate(build_bundle(t.documents))
        with patch('app.assistant_business.run_business_analysis', return_value=answer), \
                patch('app.business_review.c1_workflow.run_c1', return_value={'items': {}}):
            rows, decision = evaluate_review(t, [result], run_models=True)
        self.assertIn('transaction_groups', decision)
        self.assertEqual(len([r for r in rows if r['rule_id'] == 'R17S01']), 1)
        self.assertNotIn('transaction_scope', rows[0])


if __name__ == '__main__':
    unittest.main()
