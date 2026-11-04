"""Isolated durable adapter contracts replacing removed Future/process overlays.

SQLite/native in-memory connector fixtures do not prove PG transaction durability.
"""
from copy import deepcopy
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import ExecutionRequest, Role, User
from app.execution import service
from app.execution.queue import get_queue_app
from app.parsing import jobs, task_submission
from app.parsing.contracts import ParseError
from app.parsing.migrate_receipts import import_receipt, migrate


class QueueRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(os.environ.get('BUSINESS_EXECUTION_MODE'),'isolated_test')
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.engine=create_engine('sqlite:///:memory:')
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions=sessionmaker(bind=self.engine)
        self.queue=get_queue_app(self.engine)
        self.batch='a'*32
        original=self.root/'uploads'/self.batch/'01-stored.pdf'
        original.parent.mkdir(parents=True)
        original.write_bytes(b'isolated synthetic original')
        self.upload=dict(filename='synthetic-payment.pdf',path=str(original),
            pdf_url=f'uploads/{self.batch}/{original.name}',type_code='PAYMENT_INSTRUCTION',
            source_sha256=hashlib.sha256(original.read_bytes()).hexdigest())
        self.result=dict(parse_run_id=self.batch,documents=[dict(doc_code='TEST-PI',
            type_code='PAYMENT_INSTRUCTION',source_filename=self.upload['filename'],
            pdf_file=self.upload['pdf_url'],source_sha256=self.upload['source_sha256'],fields=[])])
        with self.sessions() as db:
            db.add_all([User(id=i,username=f'synthetic-owner-{i}',display_name='Synthetic only',
                hashed_password='synthetic',role=Role.OPERATOR) for i in (37,38)])
            db.commit()
        for item in (patch.object(jobs,'_sessions',return_value=self.sessions),
                     patch('app.config.UPLOAD_DIR',self.root/'uploads'),
                     patch.object(jobs,'data_dir',return_value=self.root/'legacy')):
            item.start()
            self.addCleanup(item.stop)

    def accept(self,automatic=True):
        return jobs.submit([self.upload],37,create_task=automatic)

    def request(self):
        with self.sessions() as db:
            row=db.get(ExecutionRequest,self.batch)
            return {k:deepcopy(getattr(row,k)) for k in
                ('id','owner_id','stage','batch_id','input_version','payload','result','task_id')}

    def completed(self):
        run_id=self.accept(False)
        with self.sessions() as db:
            service.complete_execution(db,run_id,self.result)
            db.commit()
            row=db.get(ExecutionRequest,run_id)
            self.queue.connector.jobs[row.job_id]['status']='succeeded'
        return run_id

    def legacy(self,state='completed'):
        folder=self.root/'legacy'
        folder.mkdir(exist_ok=True)
        path=folder/(self.batch+'.json')
        path.write_text(json.dumps(dict(id=self.batch,owner_id=37,state=state,
            create_task=True,result=self.result,created_at='2031-01-01T00:00:00+00:00')))
        return path

    def test_acceptance_records_original_name_digest_and_portable_path(self):
        run_id=self.accept()
        self.assertEqual(run_id,self.batch)
        manifest=self.request()['payload']['uploads']
        self.assertEqual(manifest[0]['filename'],self.upload['filename'])
        self.assertEqual(manifest[0]['source_sha256'],self.upload['source_sha256'])
        self.assertNotIn('path',manifest[0])
        self.assertEqual(jobs.read_run(run_id,37)['state'],'queued')

    def test_duplicate_acceptance_reuses_request_and_job(self):
        self.assertEqual(self.accept(),self.accept())
        with self.sessions() as db:
            self.assertEqual(len(db.scalars(select(ExecutionRequest)).all()),1)
        self.assertEqual(len(self.queue.connector.jobs),1)

    def test_failed_commit_does_not_return_accepted_or_delete_original(self):
        db=Mock()
        db.commit.side_effect=SQLAlchemyError('synthetic private detail')
        sessions=Mock()
        sessions.return_value.__enter__=Mock(return_value=db)
        sessions.return_value.__exit__=Mock(return_value=False)
        with patch.object(jobs,'_sessions',return_value=sessions), \
                patch.object(service,'accept_execution',return_value=SimpleNamespace(id=self.batch)):
            with self.assertRaises(HTTPException) as raised:
                self.accept()
        self.assertEqual(raised.exception.status_code,503)
        self.assertNotIn('private',str(raised.exception.detail))
        self.assertTrue(Path(self.upload['path']).is_file())

    def test_changed_original_is_rejected_before_acceptance(self):
        Path(self.upload['path']).write_bytes(b'changed synthetic bytes')
        with self.assertRaisesRegex(ParseError,'ORIGINAL_CHANGED'):
            self.accept()
        self.assertEqual(len(self.queue.connector.jobs),0)

    def test_removed_original_is_not_queued(self):
        Path(self.upload['path']).unlink()
        with self.assertRaisesRegex(ParseError,'ORIGINAL_STORAGE_UNAVAILABLE'):
            self.accept()
        self.assertEqual(len(self.queue.connector.jobs),0)

    def test_live_read_ignores_legacy_completed_status(self):
        run_id=self.accept()
        self.legacy()
        with patch.object(Path,'read_text',side_effect=AssertionError('JSON is not live authority')):
            self.assertEqual(jobs.read_run(run_id,37)['state'],'queued')

    def test_other_owner_and_unknown_id_are_not_found(self):
        run_id=self.accept()
        for identity,owner in ((run_id,38),('b'*32,37)):
            with self.assertRaises(FileNotFoundError):
                jobs.read_run(identity,owner)

    def test_database_read_failure_is_503_not_empty(self):
        run_id=self.accept()
        with patch.object(service,'get_execution',side_effect=SQLAlchemyError('synthetic private')):
            with self.assertRaises(HTTPException) as raised:
                jobs.read_run(run_id,37)
        self.assertEqual(raised.exception.status_code,503)
        self.assertNotIn('private',str(raised.exception.detail))

    def test_parse_handler_uses_saved_bytes_without_opening_database(self):
        self.accept()
        data=self.request()
        pipeline=Mock()
        pipeline.parse.return_value=deepcopy(self.result)
        with patch.object(jobs,'ParsingPipeline',return_value=pipeline), \
                patch.object(jobs,'_sessions',side_effect=AssertionError('heavy parse holds DB')):
            result=jobs._execute(data)
        self.assertEqual(result,self.result)
        self.assertEqual(pipeline.parse.call_args.args[0][0]['path'],str(Path(self.upload['path']).resolve()))
        pipeline.close.assert_called_once()

    def test_cleanup_failure_does_not_erase_completed_parse(self):
        self.accept()
        pipeline=Mock()
        pipeline.parse.return_value=deepcopy(self.result)
        pipeline.close.side_effect=RuntimeError('synthetic private close')
        with patch.object(jobs,'ParsingPipeline',return_value=pipeline),self.assertLogs(jobs._LOG,'ERROR') as logs:
            result=jobs._execute(self.request())
        self.assertEqual(result,self.result)
        self.assertNotIn('private close','\n'.join(logs.output))

    def test_parse_failure_is_not_returned_as_completed(self):
        self.accept()
        pipeline=Mock()
        pipeline.parse.side_effect=RuntimeError('synthetic parse failure')
        with patch.object(jobs,'ParsingPipeline',return_value=pipeline):
            with self.assertRaisesRegex(RuntimeError,'synthetic parse failure'):
                jobs._execute(self.request())
        pipeline.close.assert_called_once()

    def test_worker_refuses_changed_original_before_provider_call(self):
        self.accept()
        Path(self.upload['path']).write_bytes(b'changed synthetic original')
        with patch.object(jobs,'ParsingPipeline') as factory:
            with self.assertRaisesRegex(ParseError,'ORIGINAL_CHANGED'):
                jobs._execute(self.request())
        factory.assert_not_called()

    def test_result_and_followup_share_caller_transaction_and_are_idempotent(self):
        run_id=self.accept()
        with self.sessions() as db:
            service.complete_execution(db,run_id,self.result)
            service.complete_execution(db,run_id,self.result)
            db.commit()
        with self.sessions() as db:
            rows=db.scalars(select(ExecutionRequest)).all()
            child=next(r for r in rows if r.stage=='submit')
            root=db.get(ExecutionRequest,run_id)
            self.assertEqual(len(rows),2)
            self.assertEqual(root.result,self.result)
            self.assertEqual((child.owner_id,child.batch_id,child.input_version),
                (root.owner_id,root.batch_id,root.input_version))
            self.assertEqual(child.payload,{'parse_run_id':run_id,'parent_execution_id':run_id})

    def test_followup_failure_rolls_back_saved_result(self):
        run_id=self.accept()
        with self.sessions() as db:
            with patch.object(service,'accept_execution',side_effect=SQLAlchemyError('synthetic defer failure')):
                with self.assertRaises(SQLAlchemyError):
                    service.complete_execution(db,run_id,self.result)
            db.rollback()
        self.assertIsNone(self.request()['result'])

    def test_continue_completed_parse_enqueues_only_submit_once(self):
        run_id=self.completed()
        with patch.object(jobs,'ParsingPipeline') as factory:
            first=task_submission.request_task(run_id,37)
            second=task_submission.request_task(run_id,37)
        self.assertEqual(first['task_execution']['id'],second['task_execution']['id'])
        self.assertEqual(first['task_state'],'queued')
        factory.assert_not_called()

    def test_continue_failed_submit_reuses_same_job_and_parse_result(self):
        run_id=self.completed()
        first=task_submission.request_task(run_id,37)
        job_id=first['task_execution']['job_id']
        self.queue.connector.jobs[job_id]['status']='failed'
        retried=task_submission.request_task(run_id,37)
        self.assertEqual(retried['task_execution']['job_id'],job_id)
        self.assertEqual(retried['task_state'],'queued')
        self.assertEqual(jobs.read_run(run_id,37)['result'],self.result)

    def test_running_parse_is_not_reenqueued_by_continue(self):
        run_id=self.accept()
        with self.assertRaisesRegex(ValueError,'尚未完成解析'):
            task_submission.request_task(run_id,37)
        self.assertEqual(len(self.queue.connector.jobs),1)

    def test_list_preserves_review_failure_and_does_not_fake_completed(self):
        run=dict(id=self.batch,create_task=True,task_code='SYNTHETIC',state='completed',
            task_state='failed',task_error='实际阶段错误',task_error_code='AI_EXECUTION_INCOMPLETE',
            detail=None,execution={'stage':'parse'},task_execution={'stage':'review','status':'failed'})
        with patch.object(service,'list_executions',return_value=[run]) as listing:
            with self.sessions() as db:
                rows=task_submission.list_runs(SimpleNamespace(id=37,role=Role.OPERATOR),db)
        self.assertEqual(listing.call_args.kwargs,{'owner_id':37,'stage':'parse'})
        self.assertEqual(rows[0]['task_state'],'failed')
        self.assertEqual(rows[0]['task_error'],run['task_error'])
        self.assertEqual(rows[0]['task_error_code'],run['task_error_code'])

    def test_completed_import_preserves_identity_result_source_and_is_idempotent(self):
        path=self.legacy()
        before=path.read_bytes()
        self.assertEqual(import_receipt(path),self.batch)
        self.assertEqual(import_receipt(path),self.batch)
        run=jobs.read_run(self.batch,37)
        self.assertEqual(run['state'],'completed')
        self.assertEqual(run['result'],self.result)
        self.assertIsNone(run.get('task_code'))
        self.assertNotIn('task_state',run)
        self.assertEqual(len(self.queue.connector.jobs),1)
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(self.request()['payload']['legacy_receipt']['sha256'],hashlib.sha256(before).hexdigest())

    def test_migration_reports_corrupt_and_unfinished_without_scheduling(self):
        path=self.legacy('running')
        (path.parent/('b'*32+'.json')).write_text('{broken')
        report=migrate(path.parent,apply=True)
        self.assertEqual([r['action'] for r in report['records']],['not_imported','error'])
        self.assertEqual(len(self.queue.connector.jobs),0)
        self.assertEqual(json.loads(path.read_text())['state'],'running')

    def test_migration_refuses_changed_original_without_overwriting_evidence(self):
        path=self.legacy()
        before=path.read_bytes()
        Path(self.upload['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'LEGACY_ORIGINAL_UNAVAILABLE_OR_CHANGED'):
            import_receipt(path)
        self.assertEqual(len(self.queue.connector.jobs),0)
        self.assertEqual(path.read_bytes(),before)

    def test_parse_registration_is_repeatable_and_does_not_launch_work(self):
        from app.execution.registry import get_handler
        jobs.register_handlers()
        jobs.register_handlers()
        self.assertIs(get_handler('parse'),jobs._execute)
        self.assertEqual(len(self.queue.connector.jobs),0)

    def test_public_submit_registration_is_repeatable_and_does_not_launch_work(self):
        from app.execution.registry import get_handler
        from app.execution.submission import register_handlers, submit_task
        register_handlers()
        register_handlers()
        self.assertIs(get_handler('submit'),submit_task)
        self.assertEqual(len(self.queue.connector.jobs),0)

    def test_non_parse_execution_is_not_exposed_as_a_parse_run(self):
        self.completed()
        run=task_submission.request_task(self.batch,37)
        with self.assertRaises(FileNotFoundError):
            jobs.read_run(run['task_execution']['id'],37)

    def test_manual_submission_remains_visible_before_task_number_exists(self):
        run_id=self.completed()
        task_submission.request_task(run_id,37)
        with self.sessions() as db:
            rows=task_submission.list_runs(SimpleNamespace(id=37,role=Role.OPERATOR),db)
        self.assertEqual([row['id'] for row in rows],[run_id])
        self.assertEqual(rows[0]['task_state'],'queued')

    def test_cancelled_parse_does_not_pretend_a_supported_retry(self):
        self.accept()
        with self.sessions() as db:
            job_id=db.get(ExecutionRequest,self.batch).job_id
        self.queue.connector.jobs[job_id]['status']='aborted'
        with self.assertRaisesRegex(ValueError,'Cancelled work'):
            task_submission.request_task(self.batch,37)
        self.assertEqual(jobs.read_run(self.batch,37)['state'],'interrupted')
        self.assertEqual(len(self.queue.connector.jobs),1)

    def test_upload_acceptance_error_preserves_original_and_source_manifest(self):
        from app.routers import parsing
        file=UploadFile(filename='synthetic-original.pdf',file=io.BytesIO(b'synthetic source'))
        with patch.object(parsing,'UPLOAD_DIR',self.root/'uploads'), \
                patch.object(jobs,'submit',side_effect=HTTPException(503,'synthetic commit uncertainty')):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(parsing.create_run(files=[file],document_types=None,create_task=True,
                    user=SimpleNamespace(id=37)))
        self.assertEqual(raised.exception.status_code,503)
        manifests=list((self.root/'uploads').glob('*/.manifest.json'))
        self.assertEqual(len(manifests),1)
        manifest=json.loads(manifests[0].read_text(encoding='utf-8'))
        source=manifest['uploads'][0]
        self.assertEqual(source['filename'],'synthetic-original.pdf')
        self.assertEqual(source['source_sha256'],hashlib.sha256(b'synthetic source').hexdigest())
        self.assertTrue(jobs._material_path(source['pdf_url']).is_file())
        self.assertNotIn('state',manifest)
        self.assertNotIn('path',source)


if __name__=='__main__':
    unittest.main()
