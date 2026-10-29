"""Opt-in real PG checks. All synthetic rows remain in rolled-back transactions."""
from contextlib import nullcontext
import os
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.database import engine
from app.models import ExecutionRequest, Role, User
from app.execution import service
from app.parsing import jobs


@unittest.skipUnless(os.getenv('PARSER_PG_MECHANISM_TEST')=='1','Explicit isolated PG opt-in required')
class ParsingExecutionPostgresTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(engine.dialect.name,'postgresql')
        self.db=Session(engine)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.batch=uuid.uuid4().hex
        self.owner=User(username='parser-mechanism-'+self.batch,display_name='Isolated mechanism fixture',
            hashed_password='synthetic-no-login',role=Role.OPERATOR)
        self.db.add(self.owner)
        self.db.flush()
        self.owner_id=self.owner.id

    def accept(self):
        return service.accept_execution(self.db,owner_id=self.owner_id,stage='parse',
            batch_id=self.batch,input_version='synthetic-v1',execution_id=self.batch,
            payload={'create_task':True,'filenames':['isolated synthetic reference.pdf']})

    def assert_absent_from_other_connection(self,request_ids,job_ids):
        with engine.connect() as connection:
            for identity in request_ids:
                self.assertEqual(connection.execute(text(
                    'SELECT count(*) FROM execution_requests WHERE id=:id'),{'id':identity}).scalar_one(),0)
            for identity in job_ids:
                self.assertEqual(connection.execute(text(
                    'SELECT count(*) FROM procrastinate_jobs WHERE id=:id'),{'id':identity}).scalar_one(),0)

    def test_acceptance_and_native_queue_are_atomic_and_rollback_together(self):
        root=self.accept()
        job_id=root.job_id
        duplicate=self.accept()
        self.assertEqual((duplicate.id,duplicate.job_id),(root.id,job_id))
        self.assert_absent_from_other_connection([self.batch],[job_id])
        with patch.object(jobs,'_sessions',return_value=lambda:nullcontext(self.db)):
            actual=jobs.read_run(self.batch,self.owner_id)
        self.assertEqual(actual['state'],'queued')
        self.db.rollback()
        self.assert_absent_from_other_connection([self.batch],[job_id])

    def test_result_and_followup_enqueue_rollback_in_same_real_transaction(self):
        root=self.accept()
        root_id=root.id
        class SyntheticSaveFailure(RuntimeError):
            pass
        child_id=child_job=None
        try:
            with self.db.begin_nested():
                service.complete_execution(self.db,root_id,{'documents':[],'synthetic':True})
                child=self.db.scalar(select(ExecutionRequest).where(
                    ExecutionRequest.batch_id==self.batch,ExecutionRequest.stage=='submit'))
                child_id,child_job=child.id,child.job_id
                self.assertEqual(child.owner_id,self.owner_id)
                self.assertEqual(child.input_version,root.input_version)
                self.assertEqual(service.get_execution(self.db,child.id,self.owner_id)['state'],'queued')
                raise SyntheticSaveFailure('isolated rollback after real enqueue')
        except SyntheticSaveFailure:
            pass
        self.db.expire_all()
        self.assertIsNone(self.db.get(ExecutionRequest,root_id).result)
        self.assertIsNone(self.db.get(ExecutionRequest,child_id))
        self.assertEqual(self.db.execute(text('SELECT count(*) FROM procrastinate_jobs WHERE id=:id'),
            {'id':child_job}).scalar_one(),0)
        self.assert_absent_from_other_connection([root_id,child_id],[root.job_id,child_job])

    def test_completed_import_uses_native_terminal_fact_and_never_starts_review(self):
        root=service.import_completed_execution(self.db,execution_id=self.batch,
            owner_id=self.owner_id,stage='parse',batch_id=self.batch,input_version='synthetic-v1',
            payload={'create_task':True,'legacy_receipt':{'sha256':'0'*64}},
            result={'documents':[],'synthetic_evidence_only':True})
        job_id=root.job_id
        self.db.flush()
        observed=service.get_execution(self.db,root.id,self.owner_id)
        self.assertEqual(observed['state'],'completed')
        self.assertEqual(observed['execution']['status'],'completed')
        self.assertIsNone(observed['task_code'])
        self.assertNotIn('task_state',observed)
        self.assertEqual(len(self.db.scalars(select(ExecutionRequest).where(
            ExecutionRequest.batch_id==self.batch)).all()),1)
        self.db.rollback()
        self.assert_absent_from_other_connection([self.batch],[job_id])


if __name__=='__main__':
    unittest.main()
