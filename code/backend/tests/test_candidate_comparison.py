import copy
import unittest
from types import SimpleNamespace
from app.business_review.service import _candidate_comparisons


def doc(code, seller, issues=None):
    candidate = dict(normalized_value=seller, raw_value=seller, issues=issues or [],
        source=dict(page=1,bbox=[.1,.1,.3,.2]))
    return SimpleNamespace(doc_code=code, type_code='COMMERCIAL_CONTRACT' if code=='C' else 'PROFORMA_INVOICE',
        pdf_file='uploads/test/'+code+'.pdf', field_sources={}, fields={'seller':None,
        '_parsing': {'fields': {'seller': {'machine': {'status':'needs_review','candidates':[candidate]}}}}})


class CandidateComparisonTests(unittest.TestCase):
    def test_grounded_difference_is_reference_without_confirming_or_passing(self):
        docs=[doc('C','Supplier Alpha'),doc('I','Supplier Beta')]
        original=copy.deepcopy([d.fields for d in docs])
        finding=dict(rule_id='SUPPORTING__SELLER',status='needs_review',requires_resolution=True)
        _candidate_comparisons(SimpleNamespace(documents=docs),[finding])
        reference=finding['candidate_reference']
        self.assertEqual(reference['status'],'unverified')
        self.assertIn('不一致',reference['why'])
        self.assertTrue(reference['evidence'])
        self.assertEqual(finding['status'],'needs_review')
        self.assertTrue(finding['requires_resolution'])
        self.assertEqual([d.fields for d in docs],original)

    def test_ungrounded_candidate_cannot_supply_comparison_value(self):
        docs=[doc('C','Supplier Alpha',['RAW_VALUE_NOT_GROUNDED']),doc('I','Supplier Beta')]
        finding=dict(rule_id='SUPPORTING__SELLER',status='needs_review',requires_resolution=True)
        _candidate_comparisons(SimpleNamespace(documents=docs),[finding])
        reference=finding.get('candidate_reference',{})
        self.assertNotIn('Supplier Alpha',str(reference.get('evidence')))
