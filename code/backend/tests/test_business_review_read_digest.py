"""Isolated counterexamples for read-cache identity and unchanged review semantics."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session

from app import models
from app.database import Base
from app.business_review import read_digest
from app.business_review.service import input_fingerprint, run_response


class ReadDigestTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, autoflush=False)
        self.tmp = TemporaryDirectory()
        self.upload = patch('app.config.UPLOAD_DIR', Path(self.tmp.name))
        self.upload.start()
        Path(self.tmp.name, 'original.pdf').write_bytes(b'isolated original')
        self.task = models.ReviewTask(task_code='SYNTHETIC', borrower='Synthetic',
            drawdown_currency='USD', drawdown_amount=100, status=models.TaskStatus.TO_RECHECK)
        self.task.documents.append(models.Document(doc_code='FOL',
            type_code=models.DocumentType.FACILITY_LETTER, fields={'amount': '100'},
            field_sources={'amount': {'quote': '100', 'page': 1}}, pdf_file='uploads/original.pdf'))
        self.db.add(self.task)
        self.db.commit()
        self.task_id = self.task.id
        self.doc_id = self.task.documents[0].id
        self.db.expunge_all()
        self.task = self.db.get(models.ReviewTask, self.task_id)
        read_digest._CACHE.clear()

    def tearDown(self):
        read_digest._CACHE.clear()
        self.db.close()
        self.engine.dispose()
        self.upload.stop()
        self.tmp.cleanup()

    def test_same_rows_reuse_exact_original_digest(self):
        expected = input_fingerprint(self.task)
        with patch.object(read_digest, 'input_fingerprint', wraps=input_fingerprint) as full:
            self.assertEqual(expected, read_digest.input_digest_for_display(self.db, self.task))
            self.assertEqual(expected, read_digest.input_digest_for_display(self.db, self.task))
            self.assertEqual(1, full.call_count)

    def test_committed_field_source_and_header_changes_invalidate_warm_digest(self):
        original = read_digest.input_digest_for_display(self.db, self.task)
        changes = [
            (models.Document, self.doc_id, {'fields': {'amount': '101'}}),
            (models.Document, self.doc_id, {'field_sources': {'amount': {'quote': '101', 'page': 2}}}),
            (models.ReviewTask, self.task_id, {'borrower': 'Changed'}),
        ]
        for model, row_id, values in changes:
            with self.subTest(values=values):
                with Session(self.engine) as writer:
                    writer.execute(update(model).where(model.id == row_id).values(**values))
                    writer.commit()
                actual = read_digest.input_digest_for_display(self.db, self.task)
                self.assertNotEqual(original, actual)
                self.db.expire_all()
                self.assertEqual(input_fingerprint(self.task), actual)
                original = actual

    def test_changed_pdf_bytes_and_deleted_document_invalidate_digest(self):
        original = read_digest.input_digest_for_display(self.db, self.task)
        Path(self.tmp.name, 'original.pdf').write_bytes(b'changed isolated original')
        changed = read_digest.input_digest_for_display(self.db, self.task)
        self.assertNotEqual(original, changed)
        self.db.delete(self.db.get(models.Document, self.doc_id))
        self.db.commit()
        self.assertNotEqual(changed, read_digest.input_digest_for_display(self.db, self.task))

    def test_assertion_changes_force_recalculation_without_guessing_effective_status(self):
        original = read_digest.input_digest_for_display(self.db, self.task)
        self.db.add(models.FieldVerification(task_id=self.task_id, doc_id=self.doc_id,
            field_key='amount', status=models.VerificationStatus.CONFIRMED, actor_id=1,
            basis_note='', source_ref='isolated'))
        self.db.commit()
        with patch.object(read_digest, 'input_fingerprint', wraps=input_fingerprint) as full:
            actual = read_digest.input_digest_for_display(self.db, self.task)
            self.assertEqual(1, full.call_count)
        # An unbound assertion is still unknown under the existing algorithm.
        self.assertEqual(original, actual)
        self.assertEqual(input_fingerprint(self.task), actual)

    def test_unflushed_edit_bypasses_cache(self):
        original = read_digest.input_digest_for_display(self.db, self.task)
        self.task.borrower = 'Unsaved change'
        with patch.object(read_digest, '_signature', side_effect=AssertionError('must not reuse')):
            self.assertNotEqual(original, read_digest.input_digest_for_display(self.db, self.task))

    def test_concurrent_change_during_cold_read_is_not_cached(self):
        header, proof = read_digest._signature(self.db, self.task_id)
        with patch.object(read_digest, '_signature', side_effect=[(header, proof), (header, ('changed',))]):
            with self.assertRaises(HTTPException) as caught:
                read_digest.input_digest_for_display(self.db, self.task)
        self.assertEqual(409, caught.exception.status_code)
        self.assertEqual(0, len(read_digest._CACHE))

    def test_disposition_unknown_risk_and_failed_execution_remain_unchanged(self):
        digest = read_digest.input_digest_for_display(self.db, self.task)
        finding = {'finding_id': 'SYNTHETIC', 'status': 'needs_review', 'risk_level': None,
            'requires_resolution': True, 'resolution': {'action': 'confirmed', 'reason': ''},
            'c1_review': {'service_error': 'isolated_failure'}}
        run = SimpleNamespace(id=1, input_hash=digest, created_at='isolated', findings=[finding],
                              advisories={}, decision_model={'status': 'partial'})
        before = deepcopy(finding)
        response = run_response(run, self.task, current_input_digest=digest)
        self.assertTrue(response['is_current'])
        self.assertTrue(response['retryable'])
        self.assertEqual('needs_review', response['status'])
        self.assertEqual(before, finding)
        self.assertIsNone(response['findings'][0]['risk_level'])
        self.assertEqual(before['resolution'], response['findings'][0]['resolution'])


if __name__ == '__main__':
    unittest.main()
