"""Isolated rule-set CRUD, migration, definition and execution contracts."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, inspect
from sqlalchemy.orm import Session

from app import models
from app.database import Base, get_db
from app.security import get_current_user
from app.rule_management.models import TABLES, RuleHead, RuleRevision
from app.rule_management.migrate import migrate
from app.rule_management.rule_sets import import_team9, get_rule_set, create_rule, create_rule_set, team9_definitions
from app.rule_management.schemas import RuleCreate, RuleSetCreate
from app.rule_management.service import capture_snapshot, get_revision, list_rules, save_revision
from app.rule_management.schemas import RuleEdit
from app.rule_management.sdk_adapter import sdk_binding
from app.rule_engine.base import RuleResult, Status
from app.rule_engine.runner import run_all
from app.rule_engine.declarative import evaluate_rule
from app.routers.rule_sets import router as set_router
from app.routers.rule_management import router


class RuleSetTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.engine=create_engine('sqlite:///'+str(Path(self.temp.name)/'rules.db'),connect_args={'check_same_thread':False})
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine,tables=[models.User.__table__])
        with Session(self.engine) as db:
            self.actor=models.User(username='set-maker',display_name='规则集测试',hashed_password='unused',role=models.Role.OPERATOR,is_active=True)
            db.add(self.actor);db.commit();db.refresh(self.actor);db.expunge(self.actor)
        migrate(self.engine,isolated_test=True)

    def doc(self,id,value,code='CGT_GUARANTEE'):
        return SimpleNamespace(id=id,type_code=code,doc_code=f'DOC-{id}',fields={'amount':value},field_sources={},pdf_file=None)

    def test_import_preserves_original_hash_and_is_idempotent(self):
        with Session(self.engine) as db:
            before=capture_snapshot(db)
            first=import_team9(db,self.actor)
            self.assertEqual(first['imported_rule_count'],245)
            self.assertEqual(import_team9(db,self.actor)['imported_rule_count'],0)
            after=capture_snapshot(db)
            self.assertEqual(before['snapshot_hash'],after['snapshot_hash'])
            self.assertEqual(before['rules'],after['rules'])
            corporate=capture_snapshot(db,'guarantee_corporate')
            personal=capture_snapshot(db,'guarantee_personal')
            self.assertEqual(len(corporate['rules']),150)
            self.assertEqual(len(personal['rules']),95)
            self.assertFalse(set(corporate['rules']) & set(personal['rules']))
            rid=next(iter(corporate['rules']))
            binding=sdk_binding(corporate,rid,'test',[])
            self.assertEqual(binding['rule_revision']['rule_set_id'],'guarantee_corporate')
            modified=copy.deepcopy(corporate)
            modified['definition']['document_types'][0]['label']='changed'
            with self.assertRaisesRegex(ValueError,'definition hash'):
                sdk_binding(modified,rid,'test',[])
            self.assertEqual(len(list_rules(db,'disbursement')),86)
            db.commit()

    def test_source_export_has_no_expected_answers(self):
        def check(value):
            if isinstance(value,dict):
                self.assertFalse({'tests','signatureTests','expected'} & value.keys())
                for child in value.values():check(child)
            elif isinstance(value,list):
                for child in value:check(child)
        definitions=team9_definitions()
        check(definitions)
        self.assertEqual(sum(len(s['definition']['original_rule_rows']) for s in definitions),91)
        for s in definitions:
            self.assertTrue(s['definition']['source']['commit'])
            self.assertTrue(all(r['source_mapping'] for r in s['definition']['rules']))
            bank=next(r for r in s['definition']['rules'] if r['rule_id'].endswith('_bank_4'))
            self.assertTrue(bank['source_rule']['comparison']['counterpartFields'])
            self.assertIn('执行定义与适用条件',bank['ai_prompt'])

    def test_rule_set_and_rule_http_create_edit_and_delete(self):
        app=FastAPI();app.include_router(set_router);app.include_router(router)
        def database():
            with Session(self.engine) as db:yield db
        app.dependency_overrides[get_db]=database
        app.dependency_overrides[get_current_user]=lambda:self.actor
        with TestClient(app) as client:
            created=client.post('/api/settings/rule-sets',json={'id':'custom_set','name':'自定义规则集','business_stage':'other'})
            self.assertEqual(created.status_code,201,created.text)
            rule=client.post('/api/settings/rules',json={'rule_set_id':'custom_set','rule_id':'CUST_ONE','title':'查看原件','description':'按原件判断','ai_prompt':'读取全部相关原件后判断是否满足约定','dependencies':[]})
            self.assertEqual(rule.status_code,201,rule.text)
            self.assertEqual(client.get('/api/settings/rules?rule_set_id=custom_set').json()['count'],1)
            self.assertEqual(client.get('/api/settings/rules?rule_set_id=disbursement').json()['count'],86)
            deleted=client.delete('/api/settings/rules/CUST_ONE?expected_version=1')
            self.assertEqual(deleted.status_code,200,deleted.text)
            self.assertEqual(client.get('/api/settings/rules?rule_set_id=custom_set').json()['count'],0)
            imported=client.post('/api/settings/rule-sets/import-team9',json={'rule_set_id':'guarantee_personal'})
            self.assertEqual(imported.status_code,200,imported.text)
            fields=client.get('/api/settings/rules/fields?rule_set_id=guarantee_personal').json()['items']
            self.assertTrue(any(f['document_type']=='PG_NOTE' for f in fields))

    def test_only_explicit_rule_set_executes_and_subjects_are_separate(self):
        rule={'rule_id':'one','title':'金额','rule_no':1,'sub_no':1,'enabled':True,'execution_kind':'declarative_then_sdk',
              'source_rule':{'operator':'ai_review','inputs':['amount'],'objectScope':{'role':'corporate_guarantee'}},'dependencies':[]}
        snapshot={'rule_set_id':'guarantee_corporate','rules':{'one':rule},'subjects':[
            {'id':'a','name':'甲','role':'corporate_guarantee','document_ids':[1]},
            {'id':'b','name':'乙','role':'corporate_guarantee','document_ids':[2]}]}
        unexpected=SimpleNamespace(id='OLD',evaluate=lambda *_:self.fail('Disbursement rule must not execute'))
        with patch('app.rule_engine.runner.RULES',[unexpected]):
            results=run_all([self.doc(1,'1'),self.doc(2,'2')],rule_snapshot=snapshot)
        self.assertEqual([r.document_ids for r in results],[[1],[2]])
        self.assertEqual(len({r.finding_id for r in results}),2)
        self.assertEqual([r.status for r in results],[Status.WARN,Status.WARN])
        self.assertIn('甲',str(results[0].detail))
        self.assertNotIn('乙',str(results[0].detail))
        snapshot['subjects']={'subjects':snapshot['subjects'],'shared_document_ids':[3]}
        results=run_all([self.doc(1,'1'),self.doc(2,'2'),self.doc(3,'3')],rule_snapshot=snapshot)
        self.assertEqual([r.document_ids for r in results],[[1,3],[2,3]])
        self.assertEqual([r.subject_id for r in results],['a','b'])

    def test_disbursement_snapshot_does_not_run_absent_registered_rule(self):
        one=SimpleNamespace(id='ONE',name='One',dimension='A',rule_no=1,sub_no=1,
            evaluate=lambda *_:RuleResult('ONE','One','A',Status.PASS))
        absent=SimpleNamespace(id='ABSENT',evaluate=lambda *_:self.fail('Absent rule executed'))
        with patch('app.rule_engine.runner.RULES',[one,absent]):
            results=run_all([],rule_snapshot={'rules':{'ONE':{'enabled':True}},'rule_set_id':'disbursement'})
        self.assertEqual([r.rule_id for r in results],['ONE'])

    def test_declared_calculation_preserves_decimal_and_uncertainty(self):
        rule={'rule_id':'R_AMOUNT','title':'金额下限','source_rule':{'operator':'minimum_ratio','inputs':['amount','minimum','currency','required_currency'],'factor':'1'},'dependencies':[]}
        doc=self.doc(1,'100.000000000000000001')
        doc.fields.update(minimum='100.000000000000000002',currency='USD',required_currency='USD')
        self.assertEqual(evaluate_rule(rule,[doc],{'id':'case'},{}).status,Status.FAIL)
        doc.fields['required_currency']='CNY'
        self.assertEqual(evaluate_rule(rule,[doc],{'id':'case'},{}).status,Status.WARN)
        doc.fields['required_currency']='USD';del doc.fields['minimum']
        self.assertEqual(evaluate_rule(rule,[doc],{'id':'case'},{}).status,Status.WARN)

    def test_existing_head_column_migration_keeps_revision_bytes(self):
        old=create_engine('sqlite:///'+str(Path(self.temp.name)/'old.db'))
        self.addCleanup(old.dispose)
        models.User.__table__.create(old)
        with old.begin() as connection:
            connection.execute(text('CREATE TABLE rule_management_heads (rule_id VARCHAR(64) PRIMARY KEY,current_version INTEGER NOT NULL)'))
        RuleRevision.__table__.create(old)
        with old.begin() as connection:
            connection.execute(text("INSERT INTO rule_management_heads VALUES ('OLD_RULE',1)"))
            connection.execute(text("INSERT INTO rule_management_revisions (rule_id,version,content_hash,definition,enabled,actor_name,action,reason,created_at) VALUES ('OLD_RULE',1,'original-hash',:definition,1,'old','baseline_import','','2026-01-01')"),{'definition':json.dumps({'rule_id':'OLD_RULE','rule_no':1,'sub_no':1})})
        migrate(old,isolated_test=True)
        with Session(old) as db:
            self.assertEqual(db.get(RuleHead,'OLD_RULE').rule_set_id,'disbursement')
            self.assertEqual(db.get(RuleRevision,('OLD_RULE',1)).content_hash,'original-hash')
            self.assertNotIn('rule_set_id',db.get(RuleRevision,('OLD_RULE',1)).definition)


if __name__=='__main__':unittest.main()
