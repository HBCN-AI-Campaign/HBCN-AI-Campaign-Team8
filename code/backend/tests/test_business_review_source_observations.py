"""Independent annotations must not invent quality claims about parser outputs."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from scripts.accept_business_review_parser_result import score_source_observations, score_annotated_facts
from app.business_review.dataset import gold_snapshot
from app.business_review.rules import evaluate
from tests.test_business_review import fact


class SourceObservationTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).parent / 'fixtures/business-review/source_observations.json'
        annotations = json.loads(source.read_text(encoding='utf-8'))
        self.docs = [
            dict(type_code='COMMERCIAL_CONTRACT',
                 source_sha256=annotations['contracts']['8']['sha256'], page_count=1,
                 fields=[dict(key='payment_terms', status='accepted',
                              value=annotations['contract_payment_clause']['expected_value'])]),
            dict(type_code='DRAWDOWN_INSTRUCTION',
                 source_sha256=annotations['shared_drawdown']['sha256'], page_count=4,
                 fields=[dict(key='borrower', status='missing', value=None)]),
            dict(type_code='PAYMENT_INSTRUCTION',
                 fields=[dict(key='payment_date', status='needs_review', value=None)]),
        ]

    def test_visible_clause_does_not_validate_missing_terms_or_date(self):
        result = score_source_observations('8', self.docs)
        self.assertEqual(result['visible_payment_clause'], 'correct')
        self.assertTrue(result['missing_borrower_safely_unresolved'])
        self.assertFalse(result['reverse_terms_supplied'])
        self.assertTrue(result['actual_payment_date_not_resolved'])
        self.assertFalse(result['payment_date_independently_validated'])

    def test_actual_date_prediction_is_reported_without_annotation_credit(self):
        self.docs[2]['fields'][0].update(status='accepted', value='2026-10-12')
        result = score_source_observations('8', self.docs)
        self.assertFalse(result['actual_payment_date_not_resolved'])
        self.assertEqual(result['payment_date_prediction']['value'], '2026-10-12')
        self.assertFalse(result['payment_date_independently_validated'])

    def test_accepted_wrong_clause_or_invented_borrower_fails_acceptance(self):
        for index, value in ((0, 'TT'), (1, 'Copied from task header')):
            docs = deepcopy(self.docs)
            docs[index]['fields'][0].update(status='accepted', value=value)
            with self.subTest(index=index), self.assertRaises(AssertionError):
                score_source_observations('8', docs)

    def test_annotation_cannot_be_reused_for_another_original(self):
        for index, changes in ((0, dict(source_sha256='0' * 64)), (1, dict(page_count=3))):
            docs = deepcopy(self.docs)
            docs[index].update(changes)
            with self.subTest(index=index), self.assertRaises(AssertionError):
                score_source_observations('8', docs)

    def test_three_gold_party_facts_do_not_claim_full_seller_scope(self):
        s=gold_snapshot('8')
        docs=[dict(doc_code=d.doc_code,type_code=d.type_code,fields=[dict(key=k,value=v,status='accepted')
              for k,v in d.fields.items()]) for d in s.documents]
        result=score_annotated_facts('8',docs,[f.model_dump(mode='json') for f in evaluate(s)])
        self.assertEqual(next(c for c in result['business_expectations_checked'] if c['rule_id']=='T05')['expected'],'pending')
        self.assertEqual(result['counts'],{'correct':27})

    def test_seller_scope_expectation_requires_waybill_name_and_evidence(self):
        s=gold_snapshot('8');fact(s,'BL1','seller','EFG有限公司')
        docs=[dict(doc_code=d.doc_code,type_code=d.type_code,fields=[dict(key=k,value=v,status='accepted')
              for k,v in d.fields.items()]) for d in s.documents]
        findings=[f.model_dump(mode='json') for f in evaluate(s)]
        result=score_annotated_facts('8',docs,findings)
        self.assertEqual(next(c for c in result['business_expectations_checked'] if c['rule_id']=='T05')['actual'],'pass')
        self.assertEqual(result['counts'],{'correct':27})
        next(f for f in findings if f['id']=='T05')['evidence']=[e for e in next(f for f in findings if f['id']=='T05')['evidence'] if e['ref']!='BL1.seller']
        with self.assertRaises(AssertionError):score_annotated_facts('8',docs,findings)
