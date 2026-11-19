"""Logical deletion preserves evidence and cannot remove active or others' work."""
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.database import Base
from app import models
from app.routers.tasks import delete_task, _get_task, list_tasks, dashboard


class TaskDeleteTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.actor = models.User(username='delete-owner', display_name='Owner', hashed_password='x', role=models.Role.OPERATOR)
        self.other = models.User(username='delete-other', display_name='Other', hashed_password='x', role=models.Role.OPERATOR)
        self.db.add_all([self.actor, self.other]); self.db.flush()
        self.task = models.ReviewTask(task_code='DELETE-TEST', borrower='Synthetic',
            drawdown_currency='USD', submitted_by=self.actor.id,
            association_data={'confirmed': True, 'groups': [{'id': 'original'}]})
        self.db.add(self.task); self.db.flush()
        self.doc = models.Document(task_id=self.task.id, doc_code='D1',
            type_code=models.DocumentType.PAYMENT_INSTRUCTION, fields={'amount': '123'}, pdf_file='shared-original.pdf')
        self.db.add(self.doc); self.db.commit()

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def test_deleted_task_disappears_after_reload_but_documents_and_history_remain(self):
        delete_task(self.task.task_code, self.db, self.actor)
        self.db.expire_all()
        saved = self.db.get(models.ReviewTask, self.task.id)
        self.assertEqual(saved.association_data['groups'], [{'id': 'original'}])
        self.assertEqual(saved.association_data['_deletion']['actor_id'], self.actor.id)
        self.assertEqual(self.db.get(models.Document, self.doc.id).fields, {'amount': '123'})
        self.assertEqual(list_tasks(False, None, self.db, self.actor), [])
        self.assertEqual(dashboard(self.db, self.actor).total_tasks, 0)
        with self.assertRaises(HTTPException) as error:
            _get_task(self.db, self.task.task_code)
        self.assertEqual(error.exception.status_code, 404)

    def test_other_operator_cannot_delete(self):
        with self.assertRaises(HTTPException) as error:
            delete_task(self.task.task_code, self.db, self.other)
        self.assertEqual(error.exception.status_code, 403)
        self.assertFalse((self.task.association_data or {}).get('_deleted'))

    def test_upload_list_does_not_resurface_deleted_task(self):
        from app.parsing.task_submission import list_runs
        delete_task(self.task.task_code, self.db, self.actor)
        run = {'id': 'old-parse', 'task_code': self.task.task_code, 'execution': {'stage': 'parse'}}
        with patch('app.parsing.jobs._service') as service:
            service.return_value.list_executions.return_value = [run]
            self.assertEqual(list_runs(self.actor, self.db), [])

    def test_old_execution_retry_cannot_resurrect_deleted_task(self):
        from app.execution.service import retry_execution
        request = models.ExecutionRequest(id='old-execution', owner_id=self.actor.id,
            task_id=self.task.id, stage='review', batch_id='batch', input_version='v1',
            idempotency_key='old-key', job_id=1, payload={})
        self.db.add(request); self.db.commit()
        with patch('app.execution.service._job', return_value={'status': 'failed'}):
            delete_task(self.task.task_code, self.db, self.actor)
        with patch('app.execution.service._job') as job:
            with self.assertRaisesRegex(ValueError, '任务已删除'):
                retry_execution(self.db, request.id, self.actor.id)
            job.assert_not_called()

    def test_actual_queue_activity_blocks_delete_even_if_task_status_stale(self):
        self.db.add(models.ExecutionRequest(id='delete-execution', owner_id=self.actor.id,
            task_id=self.task.id, stage='review', batch_id='batch', input_version='v1', idempotency_key='delete-key', job_id=1, payload={}))
        self.db.commit()
        for native in ('todo', 'doing', 'aborting'):
            with self.subTest(native=native), patch('app.execution.service._job', return_value={'status': native}):
                with self.assertRaises(HTTPException) as error:
                    delete_task(self.task.task_code, self.db, self.actor)
                self.assertEqual(error.exception.status_code, 409)
        self.assertFalse((self.task.association_data or {}).get('_deleted'))


if __name__ == '__main__':
    unittest.main()
