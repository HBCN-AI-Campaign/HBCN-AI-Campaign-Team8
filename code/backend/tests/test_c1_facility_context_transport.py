"""Reproduce amount-only projection at the actual C1/SDK boundary, offline."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.business_review.c1 import C1Client
from app.business_review.c1_rule_review import review_rules


class FacilityContextTransportTests(unittest.TestCase):
    def test_amount_rule_receives_complete_association_sources_without_selecting_or_filling(self):
        proof = {'page': 5, 'bbox': None, 'text': 'Synthetic borrower and facility source'}
        rows = [{'value': {'borrower_name': 'Synthetic borrower', 'amount': '100'},
                 'cells': {'borrower_name': {'sources': [proof]}}, 'issues': ['UNVERIFIED']}]

        def doc(kind, fields):
            return SimpleNamespace(doc_code=kind, type_code=kind, pdf_file=None,
                field_verifications=[], field_sources={'amount': proof}, fields={**fields,
                    '_parsing': {'fields': {key: {'status': 'needs_review', 'machine': {
                        'value': value, 'row_results': copy.deepcopy(rows),
                        'evidence_refs': [proof], 'extension': {'source': 'keep'},
                        'candidates': [{'normalized_value': value, 'evidence': [proof],
                                        'extension': 'keep', 'superseded': True}]}}
                        for key, value in fields.items()},
                        'facility_context': {'status': 'needs_review', 'selected_borrower_id': None}}})

        documents = [doc('FACILITY_LETTER', {'amount': '100', 'borrower': None,
            'borrowers': [{'name': 'Synthetic borrower'}], 'borrower_allocations': rows,
            'facility_terms': rows}),
            doc('DRAWDOWN_INSTRUCTION', {'amount': '1', 'borrower': None,
                                        'facility': 'Synthetic facility', 'tranche': None}),
            doc('PAYMENT_INSTRUCTION', {'remitter_name': 'Synthetic borrower'})]
        original = copy.deepcopy([d.fields for d in documents])
        task = SimpleNamespace(id=1, task_code='ASSOCIATION-OFFLINE', borrower='task metadata',
            drawdown_currency='CNY', drawdown_amount='1', documents=documents)
        rid = 'DRAWDOWN_VS_FACILITY_LETTER__AMOUNT'
        findings = [{'rule_id': rid, 'raw_status': 'warn', 'status': 'needs_review',
                     'why': 'amount comparison', 'automation_blocked': False}]
        captured = []

        def sdk(operation, payload):
            captured.append(copy.deepcopy(payload))
            return {'items': [{'id': rid, 'status': 'needs_review',
                              'reason': 'synthetic result; no field values inferred'}],
                    'model_trace': [], 'error': None}

        client = C1Client('https://jev.test/v1', 'synthetic', '', '',
                          transport=httpx.MockTransport(lambda _: httpx.Response(400)))
        self.addCleanup(client.close)
        with patch('app.business_review.c1.run_business_analysis', side_effect=sdk):
            review_rules(task, findings, client)
        self.assertEqual(len(captured), 1)
        received = {d['type_code']: d for d in captured[0]['documents']}
        self.assertEqual(set(received), {d.type_code for d in documents})
        for source in documents:
            actual = received[source.type_code]
            self.assertEqual(actual['fields'], {k: v for k, v in source.fields.items() if not k.startswith('_')})
            for key, audit in source.fields['_parsing']['fields'].items():
                for name, value in audit['machine'].items():
                    self.assertEqual(actual['machine_fields'][key][name], value)
            self.assertEqual(actual['sources'], source.field_sources)
            self.assertIsNone(actual['facility_context']['selected_borrower_id'])
        self.assertIsNone(received['DRAWDOWN_INSTRUCTION']['fields']['borrower'])
        self.assertIsNone(received['DRAWDOWN_INSTRUCTION']['fields']['tranche'])
        self.assertEqual([d.fields for d in documents], original)
        self.assertFalse(findings[0]['automation_blocked'])


if __name__ == '__main__':
    unittest.main()
