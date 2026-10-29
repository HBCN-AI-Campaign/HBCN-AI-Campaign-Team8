"""Independent read-contract checks for the compact task detail response."""
from copy import deepcopy
import unittest

from app import models
from app.business_review import verifications
from . import test_field_verifications as fixtures


class IndependentTaskReadProjectionTests(unittest.TestCase):
    setUp = fixtures.FieldVerificationTests.setUp
    tearDown = fixtures.FieldVerificationTests.tearDown
    make_task = fixtures.FieldVerificationTests.make_task

    def install_evidence(self):
        code, doc_id = self.make_task()
        source = {'page': 2, 'bbox': [.1, .2, .3, .4], 'method': 'visual',
                  'source_sha256': 'a' * 64}
        current_machine = {
            'revision': 9, 'value': '200', 'effective_value': '200',
            'verification_status': 'needs_review', 'source': source,
            'candidates': [{'value': '100', 'raw_value': 'Earlier source wording'},
                           {'value': '200', 'raw_value': 'Current source wording'}],
            'evidence_refs': [{'page': 2, 'text': 'Actual quoted evidence', 'bbox': source['bbox']}],
            'reason': 'Different numbers in supplied pages',
        }
        original = {'run_id': 'b' * 32, 'source_sha256': source['source_sha256'],
                    'fields': {'amount': {'status': 'accepted', 'final_value': '100',
                        'machine': {**current_machine, 'revision': 8, 'value': '100',
                                    'effective_value': '100',
                                    'large_history': 'older duplicate ' * 1000}}},
                    'facility_context': {'duplicate': 'old layout ' * 1000},
                    'document_errors': [{'code': 'PARTIAL_OCR', 'message': 'Page 1 uncertain'}]}
        current = {'run_id': 'c' * 32, 'source_sha256': source['source_sha256'],
                   'fields': {'amount': {'status': 'needs_review', 'final_value': '200',
                       'machine': current_machine}},
                   'field_resolution': {'errors': [{'code': 'VISUAL_UNCERTAIN'}]},
                   'document_errors': [{'code': 'PARTIAL_OCR', 'message': 'Page 1 uncertain'}],
                   'facility_context': {'duplicate': 'current layout ' * 1000}}
        stored = {'amount': '200', 'missing_value': None,
                  'line_items': [{'description': 'A', 'price': '200'}],
                  '_parsing': original, '_parsing_current': current,
                  '_field_edits': [{'field_key': 'amount', 'actor_id': 3, 'value': '200'}],
                  '_rule_fields': {'amount': {'status': 'needs_review'}},
                  '_auto_adoptions': {'amount': '200'}}
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            doc.fields = deepcopy(stored)
            doc.field_sources = {'amount': deepcopy(source)}
            doc.pdf_file = 'uploads/synthetic.pdf'
            db.commit()
        return code, doc_id, stored, source

    def test_page_read_keeps_current_evidence_and_manual_verification(self):
        code, doc_id, stored, source = self.install_evidence()
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            actor = db.query(models.User).filter_by(username='fv-reviewer').one()
            verifications.record(db, task=doc.task, doc_id=doc_id, field_key='amount',
                                 status=models.VerificationStatus.CONFIRMED, actor=actor,
                                 basis_note='Checked supplied PDF')
            db.commit()
            stored = deepcopy(doc.fields)

        compact = self.client.get(f'/api/tasks/{code}', headers=self.operator)
        complete = self.client.get(f'/api/tasks/{code}?include_audit=true', headers=self.reviewer)
        self.assertEqual(compact.status_code, 200, compact.text)
        self.assertEqual(complete.status_code, 200, complete.text)
        compact_doc = compact.json()['documents'][0]
        complete_doc = complete.json()['documents'][0]
        self.assertEqual(complete_doc['fields'], stored)
        self.assertEqual(compact_doc['fields']['amount'], '200')
        self.assertIsNone(compact_doc['fields']['missing_value'])
        self.assertEqual(compact_doc['fields']['line_items'], stored['line_items'])
        self.assertEqual(compact_doc['fields']['_field_edits'], stored['_field_edits'])
        self.assertEqual(compact_doc['field_sources']['amount'], source)
        self.assertEqual(compact_doc['pdf_file'], 'uploads/synthetic.pdf')
        self.assertEqual(compact_doc['parse_run_id'], 'b' * 32)
        self.assertEqual(compact_doc['verification_statuses']['amount'], 'confirmed')
        self.assertEqual(compact_doc['field_decisions'], complete_doc['field_decisions'])
        current = compact_doc['fields']['_parsing_current']
        self.assertEqual(current['fields'], stored['_parsing_current']['fields'])
        self.assertEqual(current['field_resolution'], stored['_parsing_current']['field_resolution'])
        self.assertEqual(current['document_errors'], stored['_parsing_current']['document_errors'])
        self.assertEqual(current['fields']['amount']['machine']['source'], source)
        self.assertEqual(current['fields']['amount']['machine']['candidates'],
                         stored['_parsing_current']['fields']['amount']['machine']['candidates'])
        self.assertEqual(current['fields']['amount']['machine']['evidence_refs'],
                         stored['_parsing_current']['fields']['amount']['machine']['evidence_refs'])
        self.assertNotIn('facility_context', current)
        self.assertNotIn('_rule_fields', compact_doc['fields'])
        self.assertNotIn('_auto_adoptions', compact_doc['fields'])
        self.assertLess(len(compact.content), len(complete.content) // 2)
        with self.sessions() as db:
            self.assertEqual(db.get(models.Document, doc_id).fields, stored)

    def test_full_audit_requires_login_and_original_only_remains_readable(self):
        code, doc_id, stored, _ = self.install_evidence()
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            doc.fields = {key: value for key, value in stored.items() if key != '_parsing_current'}
            db.commit()
        self.assertEqual(self.client.get(f'/api/tasks/{code}?include_audit=true').status_code, 401)
        compact = self.client.get(f'/api/tasks/{code}', headers=self.operator)
        full = self.client.get(f'/api/tasks/{code}?include_audit=true', headers=self.operator)
        self.assertEqual(compact.status_code, 200, compact.text)
        self.assertEqual(full.status_code, 200, full.text)
        expected = stored['_parsing']['fields']['amount']['machine']
        self.assertEqual(compact.json()['documents'][0]['fields']['_parsing']['fields']['amount']['machine'], expected)
        self.assertEqual(full.json()['documents'][0]['fields']['_parsing']['fields']['amount']['machine'], expected)


if __name__ == '__main__':
    unittest.main()
