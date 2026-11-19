"""Cross-reference review must retain body evidence independently of PI NA fields."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.c1_rule_review import review_rules


class CrossReferenceContextTests(unittest.TestCase):
    def test_na_payment_keeps_contract_body_and_both_number_values_in_sdk_grant(self):
        for target_no in ('INV-X7', 'INV-Y8'):
            with self.subTest(target_no=target_no):
                documents = [SimpleNamespace(id=i, doc_code=code, type_code=kind,
                    pdf_file=None, field_sources={}, field_verifications=[], fields=fields)
                    for i, code, kind, fields in [
                        (1, 'PAY', 'PAYMENT_INSTRUCTION', {'contract_no': 'NA', 'invoice_no': 'NA'}),
                        (2, 'CON', 'COMMERCIAL_CONTRACT', {'contract_no': 'CON-Z9'}),
                        (3, 'INV', 'PROFORMA_INVOICE', {'invoice_no': target_no}),
                    ]]
                task = SimpleNamespace(id=70, task_code='SYNTHETIC', borrower='fixture',
                    drawdown_currency='USD', drawdown_amount='1', documents=documents)
                original = copy.deepcopy([doc.fields for doc in documents])
                clause = '2.2 Payment shall follow Proforma Invoice No. INV-X7.'
                contexts = {2: {'coverage': 'complete', 'source_sha256': 'a' * 64,
                    'pages': [{'page': 1, 'text': clause, 'method': 'stored_ocr', 'block_id': 'contract-p1'}]}}
                finding = dict(finding_id='R24S03', rule_id='R24S03', status='needs_review', raw_status='warn')
                # Stub the external boundary only: preserve the actual normal
                # review input builder and C1 SDK request adapter.
                with patch('app.business_review.c1_evidence.authorized_source_context',
                           side_effect=lambda doc: copy.deepcopy(contexts.get(doc.id, {}))), \
                     patch('app.business_review.c1.run_business_analysis', return_value={
                         'items': [{'id': 'R24S03', 'status': 'needs_review', 'reason': 'Offline transport only.'}],
                         'model_trace': [], 'error': None}) as sdk:
                    review_rules(task, [finding], None)
                self.assertEqual(sdk.call_count, 1)
                sent = sdk.call_args.args[1]
                grant = sent.get('authorized_evidence', {}).get('documents', sent.get('documents', []))
                by_code = {doc['doc_code']: doc for doc in grant}
                self.assertEqual(by_code['PAY']['fields']['invoice_no'], 'NA')
                self.assertEqual(by_code['CON']['source_context']['pages'][0]['text'], clause)
                self.assertEqual(by_code['INV']['fields']['invoice_no'], target_no)
                self.assertEqual([doc.fields for doc in documents], original)


if __name__ == '__main__':
    unittest.main()
