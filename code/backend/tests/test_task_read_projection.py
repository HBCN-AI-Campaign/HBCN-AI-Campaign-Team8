"""Isolated DTO/permission regression; no OCR, model or external HTTP requests."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from sqlalchemy import event

from app import models
from app.business_review import verifications
from app.business_review.read_projection import display_fields, documents_for_display
from . import test_field_verifications as fixtures


class TaskReadProjectionTests(unittest.TestCase):
    setUp = fixtures.FieldVerificationTests.setUp
    tearDown = fixtures.FieldVerificationTests.tearDown
    make_task = fixtures.FieldVerificationTests.make_task

    def install_receipts(self):
        code, doc_id = self.make_task()
        machine = {'key': 'amount', 'label': '金额', 'value': '200', 'effective_value': '200',
            'suggested_value': '100', 'value_origin': 'ai', 'verification_status': 'needs_review',
            'revision': 7, 'reason': 'Synthetic current assessment', 'issues': ['CONFLICTING_VALUES'],
            'source': {'page': 2, 'bbox': [.1, .2, .3, .4]},
            'evidence_refs': [{'page': 2, 'text': 'Synthetic evidence ' * 100}],
            'candidates': [{'value': '100', 'raw_value': 'Synthetic previous candidate'},
                           {'value': '200', 'raw_value': 'Synthetic current candidate'}]}
        receipt = {'run_id': 'b' * 32, 'source_sha256': 'c' * 64, 'schema_version': 'fixture',
            'fields': {'amount': {'status': 'accepted', 'final_value': '100',
                'machine': {**machine, 'value': '100', 'effective_value': '100'}}},
            'document_errors': [], 'facility_context': {'allocations': ['Synthetic ' * 1000]}}
        fields = {'amount': '200', 'intentional_null': None, 'line_items': [{'description': 'Synthetic ' * 400}],
            '_parsing': receipt, '_parsing_current': {**deepcopy(receipt),
                'fields': {'amount': {'machine': machine, 'status': 'needs_review', 'final_value': '200'}},
                'field_resolution': {'errors': [{'code': 'SYNTHETIC_DIAGNOSTIC'}]}},
            '_rule_fields': {'amount': deepcopy(machine)}, '_auto_adoptions': {'amount': deepcopy(machine)},
            '_field_edits': [{'field_key': 'intentional_null', 'actor_id': 3, 'value': None}]}
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            doc.fields = fields
            doc.field_sources = {'amount': machine['source']}
            db.flush()
            actor = db.query(models.User).filter_by(username='fv-reviewer').one()
            verifications.record(db, task=doc.task, doc_id=doc.id, field_key='amount',
                status=models.VerificationStatus.CONFIRMED, actor=actor)
            db.commit()
            return code, doc_id, deepcopy(doc.fields)

    def test_compact_and_full_preserve_values_current_evidence_and_confirmations(self):
        code, doc_id, original = self.install_receipts()
        compact = self.client.get(f'/api/tasks/{code}', headers=self.reviewer)
        full = self.client.get(f'/api/tasks/{code}?include_audit=true', headers=self.reviewer)
        self.assertEqual(compact.status_code, 200, compact.text)
        self.assertEqual(full.status_code, 200, full.text)
        current, complete = compact.json()['documents'][0], full.json()['documents'][0]
        self.assertEqual(complete['fields'], original)
        self.assertEqual(current['field_decisions'], complete['field_decisions'])
        self.assertEqual(current['verification_statuses'], {'amount': 'confirmed'})
        self.assertEqual(current['field_sources'], complete['field_sources'])
        self.assertEqual(current['fields']['_parsing_current']['fields'], original['_parsing_current']['fields'])
        self.assertEqual(current['fields']['line_items'], original['line_items'])
        self.assertIsNone(current['fields']['intentional_null'])
        self.assertEqual(current['fields']['_field_edits'], original['_field_edits'])
        self.assertEqual(current['parse_run_id'], 'b' * 32)
        self.assertLess(len(compact.content), len(full.content))
        with self.sessions() as db:
            self.assertEqual(db.get(models.Document, doc_id).fields, original)
        self.assertEqual(self.client.get(f'/api/tasks/{code}?include_audit=true').status_code, 401)
        operator_read = self.client.get(f'/api/tasks/{code}?include_audit=true', headers=self.operator)
        self.assertEqual(operator_read.status_code, 200)

    def test_read_does_not_poison_orm_inputs_or_legacy_assertions(self):
        code, doc_id, original = self.install_receipts()
        with self.sessions() as db:
            saved = db.get(models.Document, doc_id)
            compact = documents_for_display(db, saved.task_id)[0]
            self.assertIsNot(saved, compact)
            self.assertEqual(saved.fields, original)
            self.assertEqual(compact.fields, display_fields(original))
            legacy = SimpleNamespace(fields={'amount': '100', '_parsing': original['_parsing'],
                '_parsing_current': original['_parsing_current']}, field_sources={}, pdf_file=None,
                field_verifications=[SimpleNamespace(id=1, field_key='amount', status='confirmed')])
            expected = verifications.effective_statuses(legacy)
            legacy.fields = display_fields(legacy.fields)
            self.assertEqual(verifications.effective_statuses(legacy), expected)
            self.assertEqual(expected, {'amount': 'confirmed'})

    def test_original_only_receipt_keeps_all_machine_candidates_and_evidence(self):
        _, _, fields = self.install_receipts()
        fields.pop('_parsing_current')
        before = deepcopy(fields)
        compact = display_fields(fields)
        self.assertEqual(compact['_parsing']['fields'], before['_parsing']['fields'])
        self.assertEqual(fields, before)

    def test_list_selects_contract_number_without_loading_document_snapshots(self):
        code, doc_id, _ = self.install_receipts()
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            doc.type_code = models.DocumentType.FACILITY_LETTER
            doc.fields = {**doc.fields, 'contract_no': '  SYNTHETIC-CONTRACT  '}
            db.commit()
        statements = []
        def capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement.lower())
        event.listen(self.engine, 'before_cursor_execute', capture)
        try:
            response = self.client.get('/api/tasks', headers=self.operator)
        finally:
            event.remove(self.engine, 'before_cursor_execute', capture)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()[0]['loan_contract_numbers'], ['SYNTHETIC-CONTRACT'])
        doc_queries = [statement for statement in statements if 'from documents' in statement]
        self.assertEqual(len(doc_queries), 1)
        self.assertIn('json_extract', doc_queries[0])
        self.assertNotIn('documents.pdf_file', doc_queries[0])
        self.assertNotIn('documents.field_sources', doc_queries[0])


if __name__ == '__main__':
    unittest.main()
