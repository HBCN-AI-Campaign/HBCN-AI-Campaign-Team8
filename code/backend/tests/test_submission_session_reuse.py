"""Real receipt verification with one isolated DB connection; no OCR/AI/network."""
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import QueuePool

from tests.test_execution_state_contract import ExecutionStateContractTests


class SubmissionSessionReuseTests(unittest.TestCase):
    def setUp(self):
        # Use existing isolated native-queue fixtures, but enforce the worker's
        # actual one-connection constraint rather than SQLite's usual pool.
        def single_connection_engine(url, **options):
            return create_engine(url, **options, poolclass=QueuePool,
                pool_size=1, max_overflow=0, pool_timeout=.05)
        with patch('tests.test_execution_state_contract.create_engine', single_connection_engine):
            ExecutionStateContractTests.setUp(self)
        from app.rule_management.migrate import migrate
        migrate(self.engine, isolated_test=True)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.uploads = Path(self.temp.name) / 'uploads'
        self.uploads.mkdir()
        upload_patch = patch('app.config.UPLOAD_DIR', self.uploads)
        upload_patch.start()
        self.addCleanup(upload_patch.stop)
        self.checked_out = self.maximum_checked_out = 0
        event.listen(self.engine, 'checkout', self._checkout)
        event.listen(self.engine, 'checkin', self._checkin)
        self.originals = []
        for code, kind, key, value in [('DD', 'DRAWDOWN_INSTRUCTION', 'purpose', 'Synthetic goods'),
                ('FOL', 'FACILITY_LETTER', 'date', '2026-01-01')]:
            source = self.uploads / (code + '.pdf')
            source.write_bytes(('synthetic original: ' + code).encode())
            self.originals.append(dict(doc_code=code, type_code=kind, pdf_file='uploads/' + source.name,
                source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                schema_version='loan-fields/1.0', issues=[], fields=[dict(key=key, label=key,
                    value=value, data_type='text', required=True, status='accepted', issues=[],
                    source={'page': 1, 'bbox': [.1, .2, .3, .4]})]))

    def _checkout(self, *_):
        self.checked_out += 1
        self.maximum_checked_out = max(self.maximum_checked_out, self.checked_out)

    def _checkin(self, *_):
        self.checked_out -= 1

    def receipt(self, db, *, stage='parse', originals=None):
        from app.execution.service import import_completed_execution
        run_id = uuid.uuid4().hex
        result = {'suggested_borrower': 'Synthetic borrower', 'suggested_currency': 'USD',
            'suggested_amount': '0.00', 'documents': deepcopy(self.originals if originals is None else originals)}
        import_completed_execution(db, execution_id=run_id, owner_id=101, stage=stage,
            batch_id=run_id, input_version='synthetic-version', payload={}, result=result)
        return run_id, result

    def document(self, run_id, original=None):
        from app.schemas import DocumentIn
        original = original or self.originals[0]
        return DocumentIn(parse_run_id=run_id, doc_code=original['doc_code'],
            type_code=original['type_code'], pdf_file=original['pdf_file'],
            fields={field['key']: field['value'] for field in original['fields']})

    def test_submit_binds_real_receipts_and_queues_once_with_single_connection(self):
        from app import models
        from app.business_review.task_creation import create_upload_task
        from app.execution.service import accept_execution
        from app.execution.submission import submit_task
        with self.sessions() as db:
            run_id, _ = self.receipt(db)
            task = create_upload_task(db, run_id, db.get(models.User, 101))
            child = accept_execution(db, owner_id=101, stage='submit', batch_id=run_id,
                input_version='synthetic-version', task_id=task.id, payload={'parse_run_id': run_id})
            request = {'id': child.id, 'owner_id': 101, 'payload': {'parse_run_id': run_id}}
            db.commit()
        with patch('app.execution.submission.SessionLocal', self.sessions), \
                patch('app.parsing.jobs._sessions', return_value=self.sessions) as nested, \
                patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'), \
                patch('app.business_review.orchestration.evaluate_snapshot') as ai:
            first = submit_task(request)
            self.assertEqual(submit_task(request), first)
            nested.assert_not_called()
            ai.assert_not_called()
        with self.sessions() as db:
            task = db.get(models.ReviewTask, first['task_id'])
            self.assertEqual(len(task.documents), 2)
            for document in task.documents:
                self.assertEqual(document.fields['_parsing']['run_id'], run_id)
                self.assertIn(document.fields['_parsing']['source_sha256'],
                    {original['source_sha256'] for original in self.originals})
            fol = next(document for document in task.documents if document.doc_code == 'FOL')
            self.assertIn('facility_context', fol.fields['_parsing'])
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 1)
            self.assertEqual(db.get(models.ExecutionRequest, request['id']).result, first)
        self.assertEqual(self.maximum_checked_out, 1)

    def test_caller_transaction_can_rollback_receipt_bound_creation_and_review(self):
        from app import models
        from app.business_review.task_creation import create_task
        from app.schemas import TaskCreate
        with self.sessions() as db:
            run_id, _ = self.receipt(db)
            db.commit()
        with self.sessions() as db, patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'):
            task = create_task(db, TaskCreate(submission_run_id=run_id,
                borrower='Synthetic borrower', drawdown_currency='USD',
                documents=[self.document(run_id, original) for original in self.originals]),
                db.get(models.User, 101))
            self.assertEqual(len(task.documents), 2)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 1)
            db.rollback()
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 0)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 0)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 0)

    def test_unknown_document_names_reach_actionable_error_without_partial_import(self):
        from app import models
        from app.business_review.task_creation import create_upload_task
        from app.execution.service import accept_execution
        from app.execution.submission import submit_task
        originals=deepcopy(self.originals)
        originals.append(dict(doc_code='UNKNOWN-01',type_code='UNKNOWN',
            source_filename='unclear.pdf',fields=[],issues=['UNKNOWN_DOCUMENT_TYPE']))
        with self.sessions() as db:
            run_id,_=self.receipt(db,originals=originals)
            task=create_upload_task(db,run_id,db.get(models.User,101))
            child=accept_execution(db,owner_id=101,stage='submit',batch_id=run_id,
                input_version='synthetic-version',task_id=task.id,payload={'parse_run_id':run_id})
            request=dict(id=child.id,owner_id=101,payload={'parse_run_id':run_id})
            task_id=task.id
            db.commit()
        with patch('app.execution.submission.SessionLocal',self.sessions), \
                self.assertRaises(HTTPException) as caught:
            submit_task(request)
        self.assertEqual(caught.exception.detail,dict(code='DOCUMENT_TYPE_UNRESOLVED',filenames=['unclear.pdf']))
        with self.sessions() as db:
            self.assertEqual(len(db.get(models.ReviewTask,task_id).documents),0)
            self.assertEqual(len(db.get(models.ExecutionRequest,run_id).result['documents']),3)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(),0)

    def test_shared_session_rechecks_owner_and_stage_without_closing_caller(self):
        from app.parsing import jobs
        with self.sessions() as db:
            run_id, _ = self.receipt(db)
            wrong_stage, _ = self.receipt(db, stage='submit')
            for identity, owner in [(run_id, 102), (wrong_stage, 101), ('invalid', 101)]:
                with self.assertRaises(FileNotFoundError):
                    jobs.read_run(identity, owner, db=db)
                self.assertTrue(db.in_transaction())
                self.assertEqual(db.scalar(text('select 1')), 1)
            # A newly accepted receipt is still visible in the caller's uncommitted transaction.
            self.assertEqual(jobs.read_run(run_id, 101, db=db)['state'], 'completed')

    def test_verification_keeps_original_hash_and_document_identity_checks(self):
        from app.parsing import jobs
        with self.sessions() as db:
            run_id, _ = self.receipt(db)
            document = self.document(run_id)
            fields, sources = jobs.verified_document(document, 101, db=db)
            self.assertEqual(fields['purpose'], 'Synthetic goods')
            self.assertEqual(sources['purpose']['page'], 1)
            with self.assertRaises(FileNotFoundError):
                jobs.verified_document(document, 102, db=db)
            with self.assertRaisesRegex(ValueError, '原件不匹配'):
                jobs.verified_document(document.model_copy(update={'type_code': 'FACILITY_LETTER'}), 101, db=db)
            (self.uploads / 'DD.pdf').write_bytes(b'changed original')
            with self.assertRaisesRegex(ValueError, '原件已变化'):
                jobs.verified_document(document, 101, db=db)

    def test_creation_reads_shared_receipt_once_and_cached_verification_rechecks_source(self):
        from app import models
        from app.business_review.task_creation import create_task
        from app.parsing import jobs
        from app.schemas import TaskCreate
        with self.sessions() as db:
            run_id, _ = self.receipt(db)
            with patch('app.parsing.jobs.read_run', wraps=jobs.read_run) as reads, \
                    patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'):
                task = create_task(db, TaskCreate(submission_run_id=run_id,
                    borrower='Synthetic borrower', drawdown_currency='USD',
                    documents=[self.document(run_id, original) for original in self.originals]),
                    db.get(models.User, 101))
                self.assertEqual(len(task.documents), 2)
                reads.assert_called_once_with(run_id, 101, db=db)
            cache = {}
            document = self.document(run_id)
            jobs.verified_document(document, 101, db=db, receipt_cache=cache)
            with self.assertRaises(FileNotFoundError):
                jobs.verified_document(document, 102, db=db, receipt_cache=cache)
            with self.assertRaisesRegex(ValueError, '原件不匹配'):
                jobs.verified_document(document.model_copy(update={'type_code': 'FACILITY_LETTER'}),
                    101, db=db, receipt_cache=cache)
            (self.uploads / 'DD.pdf').write_bytes(b'changed after cached verification')
            with self.assertRaisesRegex(ValueError, '原件已变化'):
                jobs.verified_document(document, 101, db=db, receipt_cache=cache)

    def test_standalone_receipt_reader_still_opens_and_releases_own_session(self):
        from app.parsing import jobs
        with self.sessions() as db:
            run_id, _ = self.receipt(db)
            db.commit()
        with patch('app.parsing.jobs._sessions', return_value=self.sessions) as factory:
            self.assertEqual(jobs.read_run(run_id, 101)['state'], 'completed')
            factory.assert_called_once_with()
        self.assertEqual(self.checked_out, 0)

    def test_database_read_errors_stay_503_and_do_not_close_caller(self):
        from sqlalchemy.exc import SQLAlchemyError
        from app.parsing import jobs
        with self.sessions() as db:
            db.scalar(text('select 1'))
            with patch('app.execution.service.get_execution', side_effect=SQLAlchemyError('synthetic outage')):
                with self.assertRaises(HTTPException) as raised:
                    jobs.read_run('a' * 32, 101, db=db)
            self.assertEqual(raised.exception.status_code, 503)
            self.assertEqual(raised.exception.detail['code'], 'EXECUTION_UNAVAILABLE')
            self.assertTrue(db.in_transaction())

    def test_supplement_uses_caller_session_and_preserves_receipt_binding(self):
        from app import models
        from app.business_review.supplements import apply_supplement_locked, supplement_input_digest
        from app.schemas import SupplementIn
        with self.sessions() as db:
            run_id, _ = self.receipt(db)
            task = models.ReviewTask(task_code='SYNTHETIC', borrower='', drawdown_currency='',
                submitted_by=101, status=models.TaskStatus.NEED_SUPPLEMENT)
            db.add(task)
            db.flush()
            payload = SupplementIn(input_digest=supplement_input_digest(task),
                documents=[self.document(run_id).model_dump()])
            with patch('app.parsing.jobs._sessions', return_value=self.sessions) as nested:
                audit = apply_supplement_locked(db, task, payload, db.get(models.User, 101),
                    update_fields=lambda *_: self.fail('No field update was submitted'))
                nested.assert_not_called()
            self.assertEqual(len(task.documents), 1)
            self.assertEqual(task.documents[0].fields['_parsing']['run_id'], run_id)
            self.assertEqual(audit['changes'][0]['source_doc_code'], 'DD')
            db.rollback()

