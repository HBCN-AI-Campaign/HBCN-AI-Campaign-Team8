"""Schedule ownership, whole-clause evidence and independent rule boundaries."""
import asyncio
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.contracts import Snapshot
from app.business_review.decision import semantic_refs, supported_answer
from app.business_review.durability import checkpoint_store
from app.business_review.graph import run_review
from app.business_review.rules import evaluate
from tests.test_business_review_facility import fixture, prepare
from tests.test_parsing_term_facts import clause, revolving


def add_field(task, receipt, index, key, value, **extra):
    receipt[index]['fields'].append(dict(key=key, value=deepcopy(value), status='accepted',
        confidence=.99, source=dict(page=1, quote=str(value)), **extra))
    task.documents[index].fields[key] = deepcopy(value)


def term_fixture(rows=None, currency='USD'):
    task, receipt = fixture()
    add_field(task, receipt, 1, 'optional_fields_checked', True)
    receipt[1]['fields'][2]['value'] = currency
    task.documents[1].fields['currency'] = currency
    task.drawdown_currency = currency
    rows = rows if rows is not None else [
        clause('Revolving Loan', 'Utilization', revolving(ccy1='USD', ccy2='EUR')),
        clause('Revolving Loan', 'Interest', 'Ordinary interest is agreed by the Lender and Borrower.'),
        clause('Revolving Loan', 'Purpose', 'Working capital and trade purchases only.'),
        clause('Revolving Loan', 'Default Interest', 'Default interest is 150% of the applicable ordinary rate.'),
    ]
    add_field(task, receipt, 0, 'facility_terms', [r['value'] for r in rows], row_results=deepcopy(rows))
    return task, receipt


def result(snapshot, rid):
    return next(f for f in evaluate(snapshot) if f.id == rid)


class BusinessTermTests(unittest.TestCase):
    def test_currency_uses_current_schedule_and_original_cells_not_global_scalar(self):
        task, receipt = term_fixture()
        receipt[0]['fields'][3]['value'] = ['CNY']
        task.documents[0].fields['allowed_currencies'] = ['CNY']
        snapshot = prepare(task, receipt)
        self.assertEqual(snapshot.facility_assessment.terms.status, 'ready')
        finding = result(snapshot, 'A07')
        self.assertEqual(finding.status, 'pass')
        self.assertNotIn('F1.allowed_currencies', {e.ref for e in finding.evidence})
        self.assertTrue(any('_records.facility_terms' in e.ref and 'Utilization' in str(e.value)
                            for e in finding.evidence))

    def test_disallowed_currency_fails_without_faking_a_currency_conversion(self):
        task, receipt = term_fixture(currency='CNY')
        snapshot = prepare(task, receipt)
        self.assertEqual(snapshot.facility_assessment.status, 'needs_review')
        self.assertEqual(snapshot.facility_assessment.terms.status, 'ready')
        self.assertEqual(result(snapshot, 'A07').status, 'fail')
        self.assertEqual(result(snapshot, 'A08').status, 'pending')

    def test_permitted_drawdown_currency_does_not_prove_nominal_limit_conversion(self):
        rows = [clause('Revolving Loan', 'Utilization', revolving())]
        task, receipt = term_fixture(rows, currency='CNY')
        snapshot = prepare(task, receipt)
        self.assertEqual(result(snapshot, 'A07').status, 'pass')
        self.assertEqual(result(snapshot, 'A08').status, 'pending')

    def test_incomplete_or_low_cell_proof_cannot_fall_back_to_global_currency(self):
        for defect in ('collection', 'low', 'missing', 'changed', 'source', 'duplicate'):
            with self.subTest(defect=defect):
                task, receipt = term_fixture()
                field = receipt[0]['fields'][-1]
                cell = field['row_results'][0]['cells']['clause_text']
                if defect == 'collection': field['status'] = 'needs_review'
                elif defect == 'low': cell['sources'][0]['score'] = .89
                elif defect == 'missing': cell['sources'] = []
                elif defect == 'changed': task.documents[0].fields['facility_terms'][0]['clause_text'] += ' exception'
                elif defect == 'source': cell['sources'][0]['text'] = 'unrelated text'
                else:
                    field['row_results'].append(deepcopy(field['row_results'][0]))
                    field['value'].append(deepcopy(field['value'][0]))
                    task.documents[0].fields['facility_terms'] = deepcopy(field['value'])
                self.assertEqual(result(prepare(task, receipt), 'A07').status, 'pending')

    def test_missing_receipt_and_forged_projection_do_not_enable_terms(self):
        task, receipt = term_fixture()
        task.documents[0].fields['_parsing'] = {'term_application': {'status': 'accepted',
            'permitted_currencies': ['USD']}}
        snapshot = prepare(task, receipt)
        from app.business_review.facility import assess_facility
        snapshot.facility_assessment = assess_facility(task, [], snapshot)
        self.assertEqual(result(snapshot, 'A07').status, 'pending')
        self.assertIsNone(semantic_refs(snapshot, 'A10'))

    def test_omitting_current_terms_cannot_hide_a_receipt_register_and_enable_global_fallback(self):
        task, receipt = term_fixture()
        task.documents[0].fields.pop('facility_terms')
        snapshot = prepare(task, receipt)
        self.assertIsNotNone(snapshot.facility_assessment.terms)
        self.assertEqual(result(snapshot, 'A07').status, 'pending')

    def test_unmatched_subject_or_operator_selection_does_not_select_a_schedule(self):
        for defect in ('borrower', 'selection', 'amount'):
            with self.subTest(defect=defect):
                task, receipt = term_fixture()
                if defect == 'borrower': task.borrower = 'UNRELATED'
                elif defect == 'amount': task.drawdown_amount = '99'
                else:
                    task.documents[0].fields['_parsing'] = {'facility_context': {'selection': {
                        'borrower_id': 'f' * 64, 'allocation_id': 'e' * 64}}}
                self.assertEqual(result(prepare(task, receipt), 'A07').status, 'pending')

    def test_normal_interest_cannot_be_filled_with_default_rate_or_global_scalar(self):
        rows = [clause('Revolving Loan', 'Utilization', revolving()),
                clause('Revolving Loan', 'Default Interest', 'Default interest is 150% of ordinary interest.')]
        task, receipt = term_fixture(rows)
        add_field(task, receipt, 0, 'interest_rate', '1%')
        add_field(task, receipt, 1, 'interest_rate', '1%')
        self.assertIsNone(semantic_refs(prepare(task, receipt), 'A10'))

    def test_semantic_context_contains_all_selected_conditions_and_no_other_facility(self):
        task, receipt = term_fixture()
        field = receipt[0]['fields'][-1]
        other = clause('Other Facility', 'Interest', 'Unrelated preferential interest 0.1%.', 38)
        field['row_results'].append(other); field['value'].append(other['value'])
        task.documents[0].fields['facility_terms'] = deepcopy(field['value'])
        add_field(task, receipt, 1, 'interest_rate', 'Fixed ordinary rate 3%')
        snapshot = prepare(task, receipt)
        refs = semantic_refs(snapshot, 'A10')
        self.assertIsNotNone(refs)
        values = [e.value for d in snapshot.documents for e in d.sources.values() if e.ref in refs]
        self.assertIn('Ordinary interest is agreed by the Lender and Borrower.', values)
        self.assertIn('Default interest is 150% of the applicable ordinary rate.', values)
        self.assertNotIn(other['value']['clause_text'], values)
        self.assertNotIn('F1.interest_rate', refs)
        self.assertFalse(supported_answer(snapshot, result(snapshot, 'A10'), ['D1.interest_rate']))
        self.assertTrue(supported_answer(snapshot, result(snapshot, 'A10'), sorted(refs)))

    def test_loan_tenor_does_not_become_an_interest_period(self):
        task, receipt = term_fixture([clause('Revolving Loan', 'Utilization', revolving())])
        add_field(task, receipt, 1, 'interest_period', '1 month')
        add_field(task, receipt, 0, 'interest_periods', ['1 month'])
        snapshot = prepare(task, receipt)
        finding = result(snapshot, 'A09')
        self.assertEqual((finding.status, finding.route), ('pending', 'facts'))
        self.assertIsNone(semantic_refs(snapshot, 'A09'))

    def test_month_or_day_span_does_not_supply_missing_repayment_schedule(self):
        task, receipt = term_fixture()
        for key, value in (('drawdown_date', '2026-01-31'), ('maturity_date', '2026-04-30')):
            add_field(task, receipt, 1, key, value)
        self.assertIsNone(semantic_refs(prepare(task, receipt), 'A11'))
        add_field(task, receipt, 1, 'repayment_schedule', 'Single bullet repayment at maturity.')
        refs = semantic_refs(prepare(task, receipt), 'A11')
        self.assertTrue({'D1.drawdown_date', 'D1.maturity_date', 'D1.repayment_schedule'} <= refs)

    def test_scoped_tenor_still_rejects_ambiguous_or_nonstandard_date_values(self):
        for date in ('20260131', '31/01/2026', '2026-02-30', True):
            with self.subTest(date=date):
                task, receipt = term_fixture()
                for key, value in (('drawdown_date', date), ('maturity_date', '2026-04-30'),
                                   ('repayment_schedule', 'Single bullet repayment.')):
                    add_field(task, receipt, 1, key, value)
                self.assertIsNone(semantic_refs(prepare(task, receipt), 'A11'))

    def test_unverified_tranche_cannot_supply_semantic_scope(self):
        for value in (None, False, 'true', 1):
            with self.subTest(value=value):
                task, receipt = term_fixture()
                receipt[1]['fields'][-1]['value'] = value
                task.documents[1].fields['optional_fields_checked'] = value
                self.assertEqual(result(prepare(task, receipt), 'A07').status, 'pending')

    def test_global_payment_threshold_is_not_a_selected_schedule_condition(self):
        task, receipt = term_fixture()
        for key, value in (('disbursement_threshold', '100'), ('disbursement_threshold_currency', 'USD')):
            add_field(task, receipt, 0, key, value)
        add_field(task, receipt, 1, 'disbursement_method', '银行受托支付')
        self.assertEqual((result(prepare(task, receipt), 'A14').status,
                          result(prepare(task, receipt), 'A14').route), ('pending', 'facts'))
        field = next(f for f in receipt[0]['fields'] if f['key'] == 'facility_terms')
        payment = clause('Revolving Loan', 'Disbursement of Loan Proceeds',
                         'Entrusted payment applies subject to the stated transaction and threshold conditions.')
        field['row_results'].append(payment); field['value'].append(payment['value'])
        task.documents[0].fields['facility_terms'] = deepcopy(field['value'])
        snapshot = prepare(task, receipt)
        self.assertEqual(result(snapshot, 'A14').route, 'semantic')
        self.assertIsNotNone(semantic_refs(snapshot, 'A14'))

    def test_cross_page_sources_all_survive_and_change_invalidates_evidence(self):
        task, receipt = term_fixture()
        cell = receipt[0]['fields'][-1]['row_results'][0]['cells']['clause_text']
        text = cell['raw_value']; split = text.index('(c)')
        first = cell['sources'][0]; first['text'] = text[:split]
        cell['sources'].append({**first, 'page': 29, 'text': text[split:]})
        snapshot = prepare(task, receipt)
        proofs = [e for e in result(snapshot, 'A07').evidence if e.field.startswith('_records.facility_terms[0].clause_text')]
        self.assertEqual({e.page for e in proofs}, {28, 29})
        self.assertEqual(len({e.ref for e in proofs}), 2)
        self.assertEqual(Snapshot.model_validate_json(snapshot.model_dump_json()).digest, snapshot.digest)
        doc = next(d for d in snapshot.documents if d.doc_code == 'F1')
        doc.fields[proofs[1].field] = 'Changed without original evidence'
        self.assertEqual(result(snapshot, 'A07').status, 'pending')

    def test_acceptance_counts_row_sources_separately_and_checks_each_original_part(self):
        from scripts.accept_business_review_parser_result import validate_receipt_sources
        task, receipt = term_fixture(); snapshot = prepare(task, receipt)
        # The isolated fixture has no physical files; the API acceptance verifies
        # actual file hashes separately before it calls this source validator.
        for doc in snapshot.documents:
            doc.file_sha256 = 'a' * 64
        scalars, parts = validate_receipt_sources(snapshot, receipt)
        self.assertEqual(scalars, sum(f['status'] == 'accepted' for d in receipt for f in d['fields']))
        self.assertGreater(parts, 12)
        proof = next(e for d in snapshot.documents for e in d.sources.values()
                     if '_records.facility_terms[0].clause_text' in e.ref)
        proof.quote = 'Unrelated quote'
        with self.assertRaises(AssertionError):
            validate_receipt_sources(snapshot, receipt)

    def test_actual_durable_graph_roundtrip_accepts_typed_schedule_assessment(self):
        task, receipt = term_fixture(); snapshot = prepare(task, receipt)
        async def exercise():
            with tempfile.TemporaryDirectory() as folder, patch('app.config.UPLOAD_DIR', Path(folder)), \
                    patch.dict('os.environ', {'BUSINESS_REVIEW_LLM_ENABLED': 'false'}):
                db = SimpleNamespace(get_bind=lambda: SimpleNamespace(
                    dialect=SimpleNamespace(name='sqlite'), url='sqlite://synthetic-term-durability'))
                async with checkpoint_store(db) as saver:
                    first = await run_review(snapshot, checkpointer=saver, thread_id='term-test')
                    recovered = await run_review(snapshot, checkpointer=saver, thread_id='term-test', resume=True)
                    self.assertEqual(first.model_dump(), recovered.model_dump())
                    saved = await saver.aget_tuple({'configurable': {'thread_id': 'term-test'}})
                    nested = saved.checkpoint['channel_values']['snapshot'].facility_assessment.terms
                    self.assertEqual(nested.status, 'ready')
        asyncio.run(exercise())
