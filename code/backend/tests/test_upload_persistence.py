"""Synthetic HTTP/queue persistence checks; no real OCR/model/browser evidence.

Use the native queue's isolated connector with external calls blocked by runner.
PostgreSQL crash recovery/transactions are verified in separate mechanism checks.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base, get_db
from app.execution import registry, submission
from app.execution.queue import QUEUE, TASK, get_queue_app
from app.parsing import jobs
from app.parsing.migrate_receipts import import_receipt
from app.parsing.registry import SCHEMA_VERSION
from app.routers import tasks
from app.routers.parsing import router as parsing_router
from app.security import create_access_token


class UploadPersistenceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.engine=create_engine('sqlite:///'+str(self.root/'isolated.db'),
            connect_args={'check_same_thread':False})
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions=sessionmaker(bind=self.engine)
        with self.sessions() as db:
            db.add_all([models.User(username=name,display_name=name,hashed_password='synthetic-no-login',role=role)
                for name,role in [('owner',models.Role.OPERATOR),('review',models.Role.REVIEWER)]])
            db.commit()
            self.owner_id=db.query(models.User).filter_by(username='owner').one().id
        self.parse_calls=[]
        self.review_calls=[]
        self.review_failure=None
        self.save_failure=None
        self.close_failure=None
        owner=self

        class OfflinePipeline:
            def parse(self,uploads,run_id=None):
                owner.parse_calls.append(run_id)
                return dict(documents=[dict(doc_code=f'TEST-PI-{i+1}',type_code='PAYMENT_INSTRUCTION',
                    source_filename=item['filename'],pdf_file=item['pdf_url'],
                    source_sha256=hashlib.sha256(Path(item['path']).read_bytes()).hexdigest(),
                    schema_version=SCHEMA_VERSION,issues=[],fields=[dict(key='amount',label='金额',value='125.50',
                        data_type='money',status='accepted',required=True,
                        source={'page':1,'bbox':[.1,.1,.5,.2]},issues=[])]) for i,item in enumerate(uploads)],
                    suggested_borrower='Isolated synthetic applicant',suggested_currency='CNY',suggested_amount='125.50')

            def close(self):
                if owner.close_failure:
                    raise owner.close_failure

        def enqueue(db,task,actor_id=None,**kwargs):
            if owner.save_failure:
                raise owner.save_failure
            # Exercise the production queue boundary without real business models.
            from app.business_review.execution import enqueue_review
            enqueue_review(db,task,actor_id,advance_stage=False)
            return []

        def synthetic_review(request):
            owner.review_calls.append(request['id'])
            if owner.review_failure:
                raise owner.review_failure
            return {'task_id':request['task_id'],'isolated_test_only':True}

        self.queue=get_queue_app(self.engine)
        for item in (patch.object(jobs,'_sessions',return_value=self.sessions),
                     patch.object(submission,'SessionLocal',self.sessions),
                     patch.object(jobs,'data_dir',return_value=self.root/'legacy'),
                     patch('app.routers.parsing.UPLOAD_DIR',self.root/'uploads'),
                     patch('app.config.UPLOAD_DIR',self.root/'uploads'),
                     patch.object(jobs,'ParsingPipeline',OfflinePipeline),
                     patch('app.business_review.orchestration.run_and_persist',side_effect=enqueue),
                     patch.object(self.queue.tasks[TASK],'retry_strategy',None),
                     patch.dict(registry._handlers,{'review':synthetic_review})):
            item.start()
            self.addCleanup(item.stop)
        jobs.register_handlers()
        submission.register_handlers()
        self.app=FastAPI()
        self.app.include_router(parsing_router)
        self.app.include_router(tasks.router)

        def db_dependency():
            with self.sessions() as db:
                yield db
        self.app.dependency_overrides[get_db]=db_dependency
        self.client=TestClient(self.app)
        self.addCleanup(lambda:self.client.close())
        self.owner=self.headers('owner','operator')
        self.reviewer=self.headers('review','reviewer')

    @staticmethod
    def headers(name,role):
        return {'Authorization':'Bearer '+create_access_token(name,role)}

    def upload(self,automatic=True):
        response=self.client.post('/api/parsing/runs',headers=self.owner,
            data={'create_task':str(automatic).lower()},
            files={'files':('isolated-synthetic-payment.pdf',b'isolated synthetic bytes','application/pdf')})
        self.assertEqual(response.status_code,202,response.text)
        return response.json()['run_id']

    def drain(self):
        self.queue.run_worker(queues=[QUEUE],wait=False,listen_notify=False,
            install_signal_handlers=False,delete_jobs='never')

    def receipt(self,run_id):
        return jobs.read_run(run_id,self.owner_id)

    def test_upload_finishes_without_client_and_relogin_sees_same_task_in_both_roles(self):
        run_id=self.upload()
        self.assertEqual(self.receipt(run_id)['state'],'queued')
        self.assertEqual(self.parse_calls,[])
        self.client.close()
        self.drain()
        run=self.receipt(run_id)
        self.assertEqual((run['state'],run['task_state']),('completed','completed'),run)
        self.client=TestClient(self.app)
        for headers in (self.owner,self.reviewer):
            response=self.client.get('/api/parsing/runs',headers=headers)
            self.assertEqual(response.status_code,200,response.text)
            row=next(r for r in response.json() if r['id']==run_id)
            self.assertEqual(row['task_code'],run['task_code'])
            self.assertEqual(row['filenames'],['isolated-synthetic-payment.pdf'])
            self.assertNotIn('result',row)
            self.assertNotIn('owner_id',row)
            self.assertEqual([r['task_code'] for r in self.client.get('/api/tasks',headers=headers).json()],
                [run['task_code']])
        self.assertEqual(self.parse_calls,[run_id])
        self.assertEqual(len(self.review_calls),1)

    def test_failed_save_retains_result_and_retries_only_submit(self):
        self.save_failure=HTTPException(503,'Isolated synthetic save failure')
        run_id=self.upload()
        self.drain()
        failed=self.receipt(run_id)
        self.assertEqual((failed['state'],failed['task_state']),('completed','failed'),failed)
        original=deepcopy(failed['result'])
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(),1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(),1)
            task = db.query(models.ReviewTask).one()
            self.assertEqual(task.task_code, failed['task_code'])
            self.assertEqual(task.documents, [])
            self.assertIsNone(task.drawdown_amount)
        self.save_failure=None
        first=self.client.post(f'/api/parsing/runs/{run_id}/task',headers=self.owner)
        second=self.client.post(f'/api/parsing/runs/{run_id}/task',headers=self.owner)
        self.assertEqual((first.status_code,second.status_code),(202,202))
        self.assertEqual(first.json()['task_execution']['id'],second.json()['task_execution']['id'])
        self.drain()
        saved=self.receipt(run_id)
        self.assertEqual(saved['task_state'],'completed',saved)
        self.assertEqual(saved['result'],original)
        self.assertEqual(self.parse_calls,[run_id])
        self.assertEqual(len(self.review_calls),1)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(),1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(),1)

    def test_legacy_process_marker_cannot_overwrite_authoritative_completed_job(self):
        run_id=self.upload()
        self.drain()
        saved=self.receipt(run_id)
        folder=self.root/'legacy'
        folder.mkdir()
        (folder/(run_id+'.json')).write_text(json.dumps(dict(id=run_id,owner_id=self.owner_id,
            state='running',process='old-synthetic-process',task_state='queued',result=None)))
        self.client.close()
        self.client=TestClient(self.app)
        read=self.client.get(f'/api/parsing/runs/{run_id}',headers=self.owner)
        self.assertEqual(read.status_code,200,read.text)
        self.assertEqual(read.json()['task_code'],saved['task_code'])
        self.assertEqual(read.json()['task_state'],'completed')
        self.assertEqual(self.parse_calls,[run_id])
        self.assertEqual(len(self.review_calls),1)

    def test_standalone_parse_stays_draft_until_continue_and_is_not_parsed_again(self):
        run_id=self.upload(False)
        self.drain()
        run=self.receipt(run_id)
        self.assertEqual(run['state'],'completed')
        self.assertIsNone(run['task_code'])
        self.assertEqual(self.client.get('/api/parsing/runs',headers=self.reviewer).json(),[])
        continued=self.client.post(f'/api/parsing/runs/{run_id}/task',headers=self.owner)
        self.assertEqual(continued.status_code,202,continued.text)
        listing=self.client.get('/api/parsing/runs',headers=self.owner)
        self.assertEqual(listing.json()[0]['task_state'],'queued')
        self.drain()
        self.assertEqual(self.receipt(run_id)['task_state'],'completed')
        self.assertEqual(self.parse_calls,[run_id])

    def test_native_interrupted_parse_is_visible_without_claiming_completion(self):
        run_id=self.upload()
        job_id=self.receipt(run_id)['execution']['job_id']
        self.queue.connector.jobs[job_id]['status']='aborted'
        for headers in (self.owner,self.reviewer):
            response=self.client.get('/api/parsing/runs',headers=headers)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()[0]['state'],'interrupted')
            self.assertEqual(response.json()[0]['task_code'], self.receipt(run_id)['task_code'])
            self.assertIsNotNone(response.json()[0]['task_code'])
        self.assertEqual(self.parse_calls,[])

    def test_completed_legacy_import_keeps_parse_identity_without_auto_review(self):
        run_id=self.upload(False)
        self.drain()
        run=self.receipt(run_id)
        # Use a second historical ID referencing the same immutable synthetic file.
        legacy_id='f'*32
        historical=deepcopy(run['result'])
        historical['parse_run_id']=legacy_id
        folder=self.root/'legacy'
        folder.mkdir()
        path=folder/(legacy_id+'.json')
        path.write_text(json.dumps(dict(id=legacy_id,owner_id=self.owner_id,state='completed',
            create_task=True,result=historical)))
        before=path.read_bytes()
        import_receipt(path)
        imported=self.receipt(legacy_id)
        self.assertEqual(imported['state'],'completed')
        self.assertIsNone(imported['task_code'])
        self.assertNotIn('task_state',imported)
        self.assertEqual(self.review_calls,[])
        self.assertEqual(path.read_bytes(),before)
        response=self.client.post(f'/api/parsing/runs/{legacy_id}/task',headers=self.owner)
        self.assertEqual(response.status_code,202,response.text)
        self.drain()
        self.assertEqual(self.receipt(legacy_id)['task_state'],'completed')
        self.assertEqual(self.parse_calls,[run_id])

    def test_repeated_task_creation_keeps_one_mapping_and_review_execution(self):
        run_id=self.upload()
        self.drain()
        document=self.receipt(run_id)['result']['documents'][0]
        payload=dict(submission_run_id=run_id,borrower='Isolated synthetic applicant',
            drawdown_currency='CNY',drawdown_amount='125.50',documents=[dict(parse_run_id=run_id,
                doc_code=document['doc_code'],type_code=document['type_code'],pdf_file=document['pdf_file'],
                fields={'amount':'125.50'})])
        first=self.client.post('/api/tasks',headers=self.owner,json=payload)
        again=self.client.post('/api/tasks',headers=self.owner,json=payload)
        self.assertEqual((first.status_code,again.status_code),(201,201))
        self.assertEqual(first.json()['task_code'],again.json()['task_code'])
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(),1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(),1)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(),1)

    def test_cleanup_failure_cannot_prevent_persisted_parse_and_submission(self):
        self.close_failure=RuntimeError('synthetic private cleanup error')
        run_id=self.upload()
        with self.assertLogs(jobs._LOG,'ERROR') as logs:
            self.drain()
        run=self.receipt(run_id)
        self.assertEqual((run['state'],run['task_state']),('completed','completed'),run)
        self.assertTrue(run['result']['documents'])
        self.assertNotIn('private cleanup','\n'.join(logs.output))
        self.assertEqual(self.parse_calls,[run_id])
        self.assertEqual(len(self.review_calls),1)


if __name__=='__main__':
    unittest.main()
