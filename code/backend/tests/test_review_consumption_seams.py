"""Offline current-field -> rule -> SDK seam; no live services or business DB."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.verifications import effective_rule_projection, field_decisions
from app.rule_engine.runner import build_bundle
from app.rule_engine.base import DocBundle, Status
from app.rule_engine.rules_v2 import R09S03_InterestPeriodInFOLOptions, R11S04_MaturityFromBenchmarkDate


def document(value, *, edited=False, key='interest_rate'):
    fields = {key: 'old rate', '_rule_fields': {key: {
        'value': 'old rate', 'status': 'mapped', 'source_field_keys': [key]}},
        '_parsing_current': {'fields': {key: {'final_value': 'old rate',
            'status': 'needs_review', 'machine': {'value': value,
                'verification_status': 'needs_review', 'reason': 'Synthetic current selection'}}}}}
    if edited:
        fields[key] = value
        fields['_field_edits'] = [{'field_key': key}]
    return SimpleNamespace(id=1, doc_code='DD', type_code='DRAWDOWN_INSTRUCTION',
        fields=fields, field_verifications=[], field_sources={}, pdf_file=None)


class ReviewConsumptionSeamTests(unittest.TestCase):
    def test_html_visible_quote_same_cell_preserves_identity_page_and_cell_boundaries(self):
        from app.business_review.c1 import _evidence_refs_supported
        from html import escape
        for markup in ('<table><tr><td>Alpha<br>Holdings</td><td>100.00</td></tr></table>',
                       escape('<table><tr><td>Alpha<br>Holdings</td><td>100.00</td></tr></table>')):
            doc = {'doc_code': 'FOL', 'sources': {'evidence': [{'page': 1, 'text': markup}]}}
            ref = {'doc_code': 'FOL', 'page': 1, 'text': 'Alpha Holdings'}
            self.assertTrue(_evidence_refs_supported([ref], [doc]))
            for changed in ({'text': 'Alpha Holdings 100.00'}, {'page': 2}, {'doc_code': 'OTHER'},
                            {'text': 'Alpha ... Holdings'}):
                self.assertFalse(_evidence_refs_supported([{**ref, **changed}], [doc]))
        deletion = {'doc_code': 'FOL', 'sources': {'evidence': [{'page': 1,
            'text': '<div>Four Hundred <del>Forty-six Fens</del></div>'}]}}
        self.assertFalse(_evidence_refs_supported([{'doc_code': 'FOL', 'page': 1,
            'text': 'Four Hundred Forty-six Fens'}], [deletion]))
        self.assertFalse(_evidence_refs_supported([{'doc_code': 'FOL', 'page': 1,
            'text': '<br>'}], [deletion]))

    def test_missing_tenor_does_not_prove_no_benchmark_is_needed(self):
        bundle = DocBundle({'FACILITY_LETTER': [{'term': None}]})
        self.assertEqual(R11S04_MaturityFromBenchmarkDate().evaluate(bundle).status, Status.WARN)

    def test_english_benchmark_case_does_not_change_applicability(self):
        bundle = DocBundle({'FACILITY_LETTER': [{'term': '12 months from First Utilisation'}]})
        self.assertEqual(R11S04_MaturityFromBenchmarkDate().evaluate(bundle).status, Status.WARN)

    def test_answer_free_capture_entry_uses_existing_rule_and_sdk_boundary(self):
        from tests.review_consumption_capture import capture_review_input
        doc = document(None)
        data = {'id': 1, 'task_code': 'CAPTURE-SYNTHETIC', 'borrower': 'Synthetic',
            'drawdown_currency': 'CNY', 'drawdown_amount': '100', 'documents': [vars(doc)]}
        before = deepcopy(data)
        captured = capture_review_input(data, ['R10S01'])
        self.assertEqual(captured['kind'], 'offline_input_capture_no_inference')
        self.assertEqual(len(captured['payloads']), 1)
        payload = captured['payloads'][0]['payload']
        self.assertIsNone(payload['authorized_evidence']['documents'][0]['fields']['interest_rate'])
        self.assertEqual(payload['items'][0]['id'], 'R10S01')
        self.assertEqual(data, before)

    def test_partial_month_options_do_not_prove_a_negative_verdict(self):
        for fol_period, drawdown_period in [('1/3/6 months', '1 month'),
                ('1 month or other periods agreed by lender', '2 months'),
                ('1 month or 3 months', 'one month')]:
            with self.subTest(fol_period=fol_period, drawdown_period=drawdown_period):
                bundle = DocBundle({'DRAWDOWN_INSTRUCTION': [{'interest_period': drawdown_period}],
                    'FACILITY_LETTER': [{'interest_period': fol_period}]})
                self.assertEqual(R09S03_InterestPeriodInFOLOptions().evaluate(bundle).status, Status.WARN)

    def test_explicit_null_selection_cannot_resurrect_old_rule_value(self):
        doc = document(None)
        before = deepcopy(doc.fields)
        self.assertIsNone(field_decisions(doc)['interest_rate']['working_value'])
        self.assertIsNone(effective_rule_projection(doc)['interest_rate']['value'])
        self.assertIsNone(build_bundle([doc]).first('DRAWDOWN_INSTRUCTION')['interest_rate'])
        self.assertEqual(doc.fields, before)

    def test_human_edit_without_confirmation_reaches_rules_as_working_value(self):
        doc = document('edited rate', edited=True)
        before = deepcopy(doc.fields)
        decision = field_decisions(doc)['interest_rate']
        self.assertEqual(decision['working_value'], 'edited rate')
        self.assertEqual(decision['verification_status'], 'needs_review')
        self.assertEqual(build_bundle([doc]).first('DRAWDOWN_INSTRUCTION')['interest_rate'], 'edited rate')
        self.assertEqual(doc.fields, before)

    def test_explicit_empty_collection_cannot_resurrect_previous_rule_rows(self):
        doc = document([], key='borrowers')
        doc.type_code = 'FACILITY_LETTER'
        self.assertEqual(build_bundle([doc]).first('FACILITY_LETTER')['borrowers'], [])

    def test_current_value_and_actual_sdk_risk_survive_isolated_save_and_compact_read(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from app import models
        from app.database import Base
        from app.business_review.c1 import C1Client
        from app.business_review.c1_rule_review import review_rules
        from app.business_review.read_projection import display_fields, review_for_display
        from app.business_review.service import input_fingerprint
        doc = document(None)
        task = SimpleNamespace(id=1, task_code='SEAM-SYNTHETIC', borrower='Synthetic',
            drawdown_currency='CNY', drawdown_amount='100', documents=[doc])
        finding = {'finding_id': 'R10S01', 'rule_id': 'R10S01', 'raw_status': 'warn',
            'status': 'needs_review', 'why': 'Synthetic original calculation'}
        response = {'items': [{'id': 'R10S01', 'status': 'needs_review',
            'reason': 'Synthetic unresolved source mark', 'reminder': ['Check original mark'],
            'risk_level': 'high', 'risk_reason': 'Synthetic rate ambiguity',
            'related_fields': [{'doc_id': 1, 'field_key': 'interest_rate'}],
            'subrule_results': []}]}
        captured = []
        def sdk(operation, payload, *, model):
            captured.append(deepcopy(payload))
            return deepcopy(response)
        with patch('app.business_review.c1.run_business_analysis', side_effect=sdk):
            review_rules(task, [finding], C1Client())
        transported = captured[0]['authorized_evidence']['documents'][0]
        self.assertIsNone(transported['fields']['interest_rate'])
        self.assertIsNone(transported['_rule_fields']['interest_rate']['value'])
        engine = create_engine('sqlite:///:memory:')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            saved_task = models.ReviewTask(task_code=task.task_code, borrower='Synthetic',
                drawdown_currency='CNY', drawdown_amount=100)
            saved_doc = models.Document(doc_code='DD', type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
                fields=deepcopy(doc.fields), field_sources={})
            saved_task.documents.append(saved_doc)
            db.add(saved_task)
            db.flush()
            saved_run = models.BusinessReviewRun(task_id=saved_task.id,
                input_hash=input_fingerprint(saved_task), status='needs_review', findings=[finding],
                decision_model={}, advisories={})
            db.add(saved_run)
            db.commit()
            task_id, doc_id = saved_task.id, saved_doc.id
            db.expire_all()
            full = deepcopy(db.get(models.BusinessReviewRun, saved_run.id).findings)
            compact = review_for_display(db, task_id).findings[0]
            for key in ('status', 'risk_level', 'risk_reason', 'related_fields', 'reminder',
                        'rule_result_before_c1'):
                self.assertEqual(compact[key], finding[key])
            self.assertEqual(compact['c1_review']['subrule_results'], [])
            self.assertEqual(db.get(models.BusinessReviewRun, saved_run.id).findings, full)
            restored = db.get(models.Document, doc_id)
            dto = SimpleNamespace(**{**vars(doc), 'fields': display_fields(restored.fields)})
            self.assertIsNone(field_decisions(dto)['interest_rate']['working_value'])


if __name__ == '__main__':
    unittest.main()
