"""Offline synthetic regressions; no paid calls or original documents."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.c1_workflow import run_c1
from app.business_review.service import _candidate_comparisons, _finding, _has_complete_source_location
from app.rule_engine.base import DocBundle
from app.rule_engine.rules import R_PaymentSumCoversDrawdown, R_SupportingGoodsFolPurpose
from app.rule_engine.runner import run_all
from app.business_review.verifications import field_decisions
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import models
from app.database import Base
from app.business_review.service import create_review_run


PAYMENT = 'DRAWDOWN_VS_PAYMENT__AMOUNT'
GOODS_FOL = 'SUPPORTING__GOODS_FOL_PURPOSE'
SOURCE = {'page': 1, 'bbox': [10, 10, 80, 30]}


def candidate_doc(kind, values):
    return SimpleNamespace(type_code=kind, doc_code=kind, pdf_file=None, field_sources={},
        fields={**{key: None for key in values}, '_parsing': {'fields': {
            key: {'status': 'unknown', 'machine': {'suggested_value': value, 'source': SOURCE}}
            for key, value in values.items()}}})


class PaymentCoverageTests(unittest.TestCase):
    def test_fp13_parser_adoption_contract_keeps_working_value_and_pending_verification(self):
        doc = candidate_doc('COMMERCIAL_CONTRACT', {'seller': 'Actual Supplier'})
        machine = doc.fields['_parsing']['fields']['seller']['machine']
        evidence = {'page': 2, 'bbox': None, 'text': 'Seller: Actual Supplier', 'score': .994, 'method': 'textin_sdk'}
        machine.update(status='accepted', value='Actual Supplier', effective_value='Actual Supplier',
            verification_status='needs_review', confidence=.994, confidence_source='ocr_block',
            adoption_basis='high_score_literal', adoption_threshold=.9,
            verification_issues=['LOW_OCR_SCORE_ON_OTHER_CITATION'], location_status='unavailable',
            source={'page': 2, 'bbox': None}, evidence_refs=[evidence], candidates=[
                {'normalized_value': 'Actual Supplier', 'issues': ['LOW_OCR_SCORE'], 'source': SOURCE},
                {'normalized_value': 'Actual Supplier', 'issues': [], 'adoption_basis': 'high_score_literal',
                 'confidence': .994, 'confidence_source': 'ocr_block', 'source': {'page': 2, 'bbox': None},
                 'evidence': [evidence]}])
        decision = field_decisions(doc)['seller']
        self.assertTrue(decision['auto_adopted'])
        self.assertEqual(decision['effective_value'], 'Actual Supplier')
        self.assertEqual(decision['verification_status'], 'needs_review')
        self.assertEqual(decision['confidence_source'], 'ocr_block')
        self.assertEqual(decision['adoption_basis'], 'high_score_literal')
        self.assertEqual(decision['verification_issues'], ['LOW_OCR_SCORE_ON_OTHER_CITATION'])

    def test_review_run_persists_working_values_and_adoption_without_editing_receipt(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            task = models.ReviewTask(task_code='SYNTHETIC-AUTO', borrower='synthetic',
                drawdown_currency='CNY', drawdown_amount=100)
            originals = []
            for kind, values in [('DRAWDOWN_INSTRUCTION', {'amount': 100, 'currency': 'CNY'}),
                                 ('PAYMENT_INSTRUCTION', {'amount': 120, 'currency': 'CNY'})]:
                doc = candidate_doc(kind, values)
                for audit in doc.fields['_parsing']['fields'].values():
                    machine = audit['machine']
                    machine.update(confidence=.95, method='vision', source={
                        'page': 1, 'text': str(machine['suggested_value'])})
                originals.append(copy.deepcopy(doc.fields['_parsing']))
                task.documents.append(models.Document(doc_code=kind, type_code=models.DocumentType(kind),
                    fields=doc.fields, field_sources={}))
            db.add(task)
            db.flush()
            run = create_review_run(db, task, run_models=False)
            finding = next(f for f in run.findings if f['rule_id'] == PAYMENT)
            self.assertEqual(finding['status'], 'pass')
            for doc, receipt in zip(task.documents, originals):
                self.assertEqual(doc.fields['currency'], 'CNY')
                self.assertEqual(doc.fields['_parsing'], receipt)
                self.assertEqual(doc.fields['_auto_adoptions']['currency']['confidence_source'], 'machine')
                self.assertEqual(doc.fields['_auto_adoptions']['currency']['verification_status'], 'unknown')
                self.assertIn('adopted_at', doc.fields['_auto_adoptions']['currency'])
                self.assertIn('actor_id', doc.fields['_auto_adoptions']['currency'])
            self.assertNotEqual(run.status, 'approved')

    def test_high_confidence_grounded_values_change_actual_rule_result(self):
        docs = [candidate_doc('DRAWDOWN_INSTRUCTION', {'amount': 12000000, 'currency': 'CNY'}),
                candidate_doc('PAYMENT_INSTRUCTION', {'amount': 440593.46, 'currency': 'CNY'})]
        for doc in docs:
            for key, audit in doc.fields['_parsing']['fields'].items():
                machine = audit['machine']
                machine.update(confidence=.95, method='vision')
                machine['source'] = {'page': 1, 'text': str(machine['suggested_value'])}
        original = copy.deepcopy([doc.fields for doc in docs])
        result = next(r for r in run_all(docs) if r.rule_id == PAYMENT)
        self.assertEqual(result.status.value, 'fail')
        self.assertIn('11,559,406.54', result.why)
        self.assertEqual(field_decisions(docs[0])['currency']['verification_status'], 'unknown')
        self.assertTrue(field_decisions(docs[0])['currency']['auto_adopted'])
        self.assertEqual([doc.fields for doc in docs], original)
        with patch('app.config.settings.BUSINESS_REVIEW_AUTO_ADOPT_CONFIDENCE', .99):
            self.assertEqual(next(r for r in run_all(docs) if r.rule_id == PAYMENT).status.value, 'warn')
        for doc in docs:
            for audit in doc.fields['_parsing']['fields'].values():
                audit['machine']['source'].pop('text')
        self.assertEqual(next(r for r in run_all(docs) if r.rule_id == PAYMENT).status.value, 'warn')

    def test_auto_adoption_never_accepts_conflicting_or_unsupported_value(self):
        doc = candidate_doc('PAYMENT_INSTRUCTION', {'currency': 'CNY'})
        machine = doc.fields['_parsing']['fields']['currency']['machine']
        machine.update(confidence=.99, source={'page': 1, 'text': 'CNY'})
        self.assertTrue(field_decisions(doc)['currency']['auto_adopted'])
        machine['confidence'] = True
        self.assertFalse(field_decisions(doc)['currency']['auto_adopted'])
        machine['confidence'] = .99
        machine['issues'] = ['EVIDENCE_BBOX_MISSING']
        self.assertTrue(field_decisions(doc)['currency']['auto_adopted'])
        machine['issues'] = ['CONFLICTING_VALUES']
        self.assertFalse(field_decisions(doc)['currency']['auto_adopted'])
        machine['issues'] = []
        machine['source']['text'] = 'USD'
        self.assertFalse(field_decisions(doc)['currency']['auto_adopted'])

    def evaluate(self, dd, *payments):
        return R_PaymentSumCoversDrawdown().evaluate(DocBundle({
            'DRAWDOWN_INSTRUCTION': [dd], 'PAYMENT_INSTRUCTION': list(payments)}))

    def test_missing_currency_or_amount_is_not_fx_or_zero(self):
        for payment in ({'amount': 440593.46}, {'currency': 'CNY'},
                        {'amount': 'N/A', 'currency': 'CNY'}):
            result = self.evaluate({'amount': 12000000, 'currency': 'CNY'}, payment)
            self.assertEqual(result.status.value, 'warn')
            self.assertTrue(result.automation_blocked)
            self.assertIn('缺少可比较字段', result.why)
            self.assertNotIn('[专项]', result.why)
        self.assertEqual(self.evaluate({'currency': 'CNY'}, {'amount': 1, 'currency': 'CNY'}).status.value, 'warn')

    def test_same_currency_gap_and_coverage_and_real_fx(self):
        dd = {'amount': 12000000, 'currency': 'CNY'}
        result = self.evaluate(dd, {'amount': 440593.46, 'currency': 'CNY'})
        self.assertEqual(result.status.value, 'fail')
        self.assertIn('11,559,406.54', result.why)
        self.assertEqual(self.evaluate(dd, {'amount': 440593.46, 'currency': 'CNY'},
            {'amount': 11559406.54, 'currency': 'CNY'}).status.value, 'pass')
        fx = self.evaluate(dd, {'amount': 440593.46, 'currency': 'USD'})
        self.assertEqual(fx.status.value, 'skip')
        self.assertIn('[专项]', fx.why)

    def test_candidate_currency_enables_reference_without_promoting_fact(self):
        docs = [candidate_doc('DRAWDOWN_INSTRUCTION', {'amount': 12000000, 'currency': 'CNY'}),
                candidate_doc('PAYMENT_INSTRUCTION', {'amount': 440593.46, 'currency': 'CNY'})]
        original = copy.deepcopy([d.fields for d in docs])
        finding = {'rule_id': PAYMENT, 'status': 'needs_review', 'requires_resolution': True}
        _candidate_comparisons(SimpleNamespace(documents=docs), [finding])
        self.assertFalse(finding['candidate_reference']['value'])
        self.assertEqual(finding['candidate_reference']['value_origin'], 'code')
        self.assertIn('11,559,406.54', finding['candidate_reference']['why'])
        self.assertEqual(finding['status'], 'needs_review')
        self.assertEqual([d.fields for d in docs], original)
        docs[1].fields['_parsing']['fields'].pop('currency')
        missing = {'rule_id': PAYMENT, 'status': 'needs_review'}
        _candidate_comparisons(SimpleNamespace(documents=docs), [missing])
        self.assertIsNone(missing['candidate_reference']['value'])
        self.assertIn('支付指令第1笔币种', missing['candidate_reference']['why'])


class GoodsFolReferenceTests(unittest.TestCase):
    def test_high_confidence_evidence_produces_actual_initial_conclusion(self):
        rid = 'SUPPORTING__PURPOSE_COVERAGE'
        docs = [candidate_doc('DRAWDOWN_INSTRUCTION', {'purpose': 'steel purchase'}),
                candidate_doc('COMMERCIAL_CONTRACT', {'goods_or_service': 'steel coils'})]
        for doc in docs:
            for audit in doc.fields['_parsing']['fields'].values():
                audit['machine']['source'] = {'page': 1, 'text': audit['machine']['suggested_value']}
        def decide(state, questions, client, **kwargs):
            return {'items': {rid: {'value': True, 'p_jev': .96, 'reason': 'threshold', 'stage': 'jev'}}}
        finding = dict(rule_id=rid, raw_status='warn', status='needs_review', requires_resolution=True,
                       automation_blocked=True)
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client'), \
             patch('app.business_review.c1_workflow.decide', side_effect=decide):
            result = run_c1(SimpleNamespace(documents=docs), [finding], _has_complete_source_location)
        self.assertEqual(finding['status'], 'pass')
        self.assertFalse(finding['requires_resolution'])
        self.assertFalse(finding['automation_blocked'])
        self.assertEqual(result['decided_nodes'], 1)
        self.assertEqual(result['provisional_nodes'], 0)
        self.assertFalse(finding['initial_review_basis']['final_approval'])

    def test_independent_rule_executes_with_scopes_without_using_purpose_coverage(self):
        docs = [candidate_doc('COMMERCIAL_CONTRACT', {'goods_or_service': 'steel coils'}),
                candidate_doc('FACILITY_LETTER', {'purpose': 'purchase of raw materials'}),
                candidate_doc('DRAWDOWN_INSTRUCTION', {'facility': 'revolving loan'})]
        finding = _finding(R_SupportingGoodsFolPurpose().evaluate(DocBundle({
            'COMMERCIAL_CONTRACT': [{'goods_or_service': 'steel coils'}],
            'FACILITY_LETTER': [{'purpose': 'purchase of raw materials'}]})))
        scopes = [dict(scope_id='loan28', doc_code='FACILITY_LETTER', field_key='facility_terms',
            facility_name='revolving loan', clause_heading='Purpose', clause_text='purchase of raw materials',
            scope={'pages': [28]}, verification_status='unverified', issues=[],
            cells={'clause_text': {'sources': [{**SOURCE, 'page': 28}]}})]
        original = copy.deepcopy([d.fields for d in docs])
        for answer in (True, False, None):
            current = copy.deepcopy(finding)
            captured = []
            def decide(state, questions, client, **kwargs):
                captured.append(json.loads(state))
                self.assertEqual(questions[0].id, GOODS_FOL)
                return {'items': {GOODS_FOL: {'value': answer, 'reason': 'synthetic independent answer', 'stage': 'jev'}}}
            with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                 patch('app.business_review.c1_workflow.facility_scopes', return_value=scopes), \
                 patch('app.business_review.c1_workflow.C1Client'), \
                 patch('app.business_review.c1_workflow.decide', side_effect=decide):
                result = run_c1(SimpleNamespace(documents=docs), [current], _has_complete_source_location)
            self.assertEqual(result['executed_nodes'], 1)
            self.assertEqual(captured[0]['facility_scopes'], scopes)
            self.assertEqual(captured[0]['scope_request'][0]['value'], 'revolving loan')
            if answer is None:
                self.assertEqual(current['status'], 'needs_review')
            else:
                self.assertEqual(current['status'], 'pass' if answer else 'fail')
        self.assertEqual([d.fields for d in docs], original)

    def test_multiple_fol_clauses_do_not_replace_missing_goods(self):
        docs = [candidate_doc('FACILITY_LETTER', {'purpose': 'purchase of raw materials'})]
        finding = _finding(R_SupportingGoodsFolPurpose().evaluate(DocBundle({})))
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client'), \
             patch('app.business_review.c1_workflow.decide', return_value={'items': {GOODS_FOL:
                {'value': None, 'reason': 'unknown', 'stage': 'human'}}}) as decision:
            result = run_c1(SimpleNamespace(documents=docs), [finding], _has_complete_source_location)
        decision.assert_called_once()
        self.assertEqual(result['executed_nodes'], 1)
        self.assertIsNone(finding['candidate_reference']['value'])


if __name__ == '__main__':
    unittest.main()
