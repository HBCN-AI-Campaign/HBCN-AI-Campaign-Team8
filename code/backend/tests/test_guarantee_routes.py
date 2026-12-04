"""Synthetic mounted-route checks of new case choices and upload propagation."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import models
from app.database import Base, get_db
from app.security import get_current_user
from app.rule_management.migrate import migrate
from app.rule_management.rule_sets import import_team9, get_rule_set
from app.business_review.review_configuration import store_config
from app.routers import tasks, parsing


class GuaranteeRouteTests(unittest.TestCase):
    def test_current_rule_overlay_uses_recorded_guarantee_set(self):
        from app.business_review.rule_settings import current_configuration_findings
        finding={'rule_id':'cgt_test','rule_revision':{'rule_set_id':'guarantee_corporate','version':1,'content_hash':'before'}}
        snapshot={'rules':{'cgt_test':{'version':2,'content_hash':'after','enabled':False}},'deleted_rules':{}}
        with patch('app.rule_management.service.capture_snapshot',return_value=snapshot) as capture:
            result=current_configuration_findings(self.db,[finding])
        capture.assert_called_once_with(self.db,'guarantee_corporate')
        self.assertTrue(result[0]['current_rule_configuration']['pending_review'])
        self.assertFalse(result[0]['current_rule_configuration']['enabled'])

    def test_parallel_phase_inherits_scoped_type_catalog(self):
        from app.parsing.parallel import run_phase
        from app.parsing.review_registry import use_definition
        from app.parsing.registry import guess_type, FIELDS
        definition={'document_types':[{'code':'CGT_RESOLUTION','label':'董事会／股东会决议','fields':[]}]}
        with use_definition(definition):
            values,_=run_phase(['03_董事会决议.pdf'],lambda index,name,emit:(guess_type(name),list(FIELDS)))
        self.assertEqual(values,[('CGT_RESOLUTION',['CGT_RESOLUTION'])])

    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        migrate(self.engine,isolated_test=True)
        self.db=Session(self.engine,expire_on_commit=False)
        self.addCleanup(self.engine.dispose); self.addCleanup(self.db.close)
        self.actor=models.User(username='maker-route',display_name='经办',hashed_password='unused',role=models.Role.OPERATOR,is_active=True)
        self.db.add(self.actor);self.db.commit()
        import_team9(self.db,self.actor);self.db.commit()
        app=FastAPI();app.include_router(tasks.router);app.include_router(parsing.router)
        app.dependency_overrides[get_db]=lambda:self.db
        app.dependency_overrides[get_current_user]=lambda:self.actor
        self.client=TestClient(app)

    def test_switch_and_subject_routes_do_not_confirm_fields(self):
        task=models.ReviewTask(task_code='G-ROUTE',borrower='测试',drawdown_currency='',submitted_by=self.actor.id)
        store_config(task,{'rule_set_id':'guarantee_personal','definition':get_rule_set(self.db,'guarantee_personal')['definition']})
        task.documents=[models.Document(doc_code='G',type_code='PG_GUARANTEE',fields={'pg_field_5':['甲','乙']},field_sources={})]
        self.db.add(task);self.db.commit()
        response=self.client.patch('/api/tasks/G-ROUTE/review-config',json={'assistant_fill_enabled':True})
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['assistant_fill_enabled'])
        self.assertEqual(response.json()['review_kind'],'guarantee')
        self.assertEqual(self.db.query(models.FieldVerification).count(),0)
        response=self.client.get('/api/tasks/G-ROUTE/subjects')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(len(response.json()['subjects']),2)
        response=self.client.put('/api/tasks/G-ROUTE/subjects',json={'subjects':[{'id':'a','name':'甲','role':'personal_guarantee','document_ids':[999]}]})
        self.assertEqual(response.status_code,422)

    def test_upload_freezes_configuration_before_worker(self):
        calls=[]
        def submit(uploads,owner,**kwargs):
            calls.append((deepcopy(uploads),deepcopy(kwargs)))
            return 'a'*32
        with patch('app.parsing.jobs.submit',side_effect=submit),patch('app.parsing.jobs.read_run',return_value={'state':'queued'}):
            response=self.client.post('/api/parsing/runs',data={'rule_set_id':'guarantee_personal','create_task':'true',
                'customer_no':'T','customer_name_zh':'测试','customer_name_en':'Test',
                'assistant_fill_enabled':'true','privacy_enabled':'true'},
                files={'files':('保证书.pdf',b'%PDF-test','application/pdf')})
        self.assertEqual(response.status_code,202,response.text)
        self.assertTrue(calls[0][1]['review_config']['privacy_enabled'])
        self.assertTrue(calls[0][1]['task_input']['review_config']['assistant_fill_enabled'])
        folder=Path(calls[0][0][0]['path']).parent
        from app.config import UPLOAD_DIR
        self.assertEqual(folder.parent.resolve(),UPLOAD_DIR.resolve())
        for file in folder.iterdir():file.unlink()
        folder.rmdir()

    def test_task_list_exposes_case_rule_set_and_switches(self):
        task=models.ReviewTask(task_code='G-LIST',borrower='测试',drawdown_currency='',submitted_by=self.actor.id)
        store_config(task,{'rule_set_id':'guarantee_personal','assistant_fill_enabled':True,'privacy_enabled':False})
        self.db.add(task);self.db.commit()
        response=self.client.get('/api/tasks')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()[0]['rule_set_id'],'guarantee_personal')
        self.assertTrue(response.json()[0]['assistant_fill_enabled'])
        self.assertEqual(response.json()[0]['review_kind'],'guarantee')

    def test_review_kind_is_a_read_projection_not_persisted_configuration(self):
        from app.business_review.review_configuration import is_guarantee
        for identity, stage, definition in [
            ('guarantee_custom', 'disbursement', {}),
            ('custom_identity', 'pre_loan', {'subject_roles':['personal_guarantee']}),
        ]:
            task=models.ReviewTask(task_code=identity,borrower='测试',drawdown_currency='',submitted_by=self.actor.id)
            config={'rule_set_id':identity,'business_stage':stage,'definition':definition}
            store_config(task,config)
            self.db.add(task);self.db.commit()
            expected='guarantee' if is_guarantee(task) else 'general'
            for path in (f'/api/tasks/{identity}',f'/api/tasks/{identity}/review-config'):
                response=self.client.get(path)
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['review_kind'],expected)
            self.assertNotIn('review_kind',task.association_data['_review_config'])
            self.assertEqual(task.association_data['_review_config'],config)
