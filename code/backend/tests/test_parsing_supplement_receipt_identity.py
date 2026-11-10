"""Cross-receipt supplement identities through the real refresh seam; no IO/AI."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.parsing_refresh import refresh_task_documents


class SupplementReceiptIdentityTests(unittest.TestCase):
    def refresh(self, *, document_id=None, document_ids=None, reverse=False, same_run=False):
        source_code = 'PAYMENT_INSTRUCTION-01'
        docs = []
        receipts = {}
        for index, task_code in enumerate((source_code, 'PAYMENT_INSTRUCTION-S01'), 1):
            run_id = '1' * 32 if same_run else str(index) * 32
            code = f'PAYMENT_INSTRUCTION-{index:02d}' if same_run else source_code
            pdf = f'uploads/{run_id}/payment-{index}.pdf'
            machine = dict(key='amount', value=str(index * 10), status='accepted', required=False,
                           data_type='money', label='金额', source=None, issues=[])
            digest = str(index) * 64
            original = dict(run_id=run_id, source_doc_code=code, source_sha256=digest,
                            fields={'amount': dict(machine=deepcopy(machine), final_value=machine['value'], status='accepted')})
            docs.append(SimpleNamespace(id=index, doc_code=task_code, type_code='PAYMENT_INSTRUCTION',
                        pdf_file=pdf, field_sources={}, field_verifications=[],
                        fields={'amount': machine['value'], '_parsing': original}))
            receipts.setdefault(run_id, {'documents': []})['documents'].append(dict(doc_code=code,
                          type_code='PAYMENT_INSTRUCTION', pdf_file=pdf, source_sha256=digest,
                          fields=[machine], issues=[]))
        if reverse:
            docs.reverse()
        task = SimpleNamespace(id=1, submitted_by=7, documents=docs)
        before = deepcopy([doc.fields for doc in docs])
        before_sources = deepcopy([doc.field_sources for doc in docs])
        model_documents = []

        def field_boundary(result, **kwargs):
            model_documents.extend((doc['source_sha256'], doc['doc_code']) for doc in result['documents'])
            result['field_resolution'] = {'errors': [], 'model_trace': [], 'attempted_ids': [], 'applied_ids': []}
            return result

        with patch('app.business_review.parsing_refresh.recover_run', side_effect=lambda run, owner: deepcopy(receipts[run])), \
             patch('app.business_review.service.input_fingerprint', return_value='frozen-task'), \
             patch('app.parsing.selective_visual.refresh_visual_sources', return_value={}), \
             patch('app.business_review.parsing_refresh._native_source_pages', return_value=([], [])), \
             patch('app.parsing.pipeline.resolve_parse_fields', side_effect=field_boundary):
            response = refresh_task_documents(task, actor_id=7, resolve_with_ai=True,
                                              document_id=document_id, document_ids=document_ids)

        self.assertEqual(response['field_resolution']['errors'], [])
        selected = [doc for doc in docs if (document_id is None or doc.id == document_id)
                    and (document_ids is None or doc.id in document_ids)]
        expected = [(doc.fields['_parsing']['source_sha256'], doc.fields['_parsing']['source_doc_code'])
                    for doc in selected]
        self.assertCountEqual(model_documents, expected)
        self.assertEqual([doc.fields['amount'] for doc in docs], [item['amount'] for item in before])
        self.assertEqual([doc.fields['_parsing'] for doc in docs], [item['_parsing'] for item in before])
        self.assertEqual([doc.field_sources for doc in docs], before_sources)
        for doc, original_fields in zip(docs, before):
            if doc not in selected:
                self.assertEqual(doc.fields, original_fields)

    def test_full_refresh_keeps_same_type_documents_from_distinct_parse_runs(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.refresh(reverse=reverse)

    def test_each_selected_document_keeps_its_own_receipt(self):
        for document_id in (1, 2):
            with self.subTest(document_id=document_id):
                self.refresh(document_id=document_id)

    def test_one_parse_run_with_two_documents_is_unchanged(self):
        self.refresh(same_run=True)

    def test_explicit_changed_document_list_stays_within_user_scope(self):
        for document_ids in ([1], [2]):
            with self.subTest(document_ids=document_ids):
                self.refresh(document_ids=document_ids)


if __name__ == '__main__':
    unittest.main()
