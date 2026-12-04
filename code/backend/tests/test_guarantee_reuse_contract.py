"""Offline contracts for scoped reuse, retry identity and legacy enum migration."""
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import dialect

from app import models
from app.business_review.incremental import basis, batch_rule_dependencies
from app.business_review.execution import enqueue_review, _assert_save_retry, _same_snapshot
from app.rule_management.migrate import extend_document_types


class GuaranteeReuseContractTests(unittest.TestCase):
    def context(self):
        documents=[NS(id=i,doc_code=f'D{i}',type_code='PG_NOTE',fields={'name':f'Person {i}'},
            field_sources={},field_verifications=[],pdf_file=None) for i in (1,2)]
        task=NS(id=1,documents=documents,borrower='Borrower',drawdown_currency='USD',drawdown_amount='1',
            association_data={'_review_config':{'rule_set_id':'guarantee_personal','privacy_enabled':False}})
        findings=[{'rule_id':'pg_bank_5','finding_id':f'pg_bank_5__{i}',
            'subject_scope':{'id':str(i),'name':f'Person {i}','role':'personal_guarantee'},
            'document_ids':[i],'status':'needs_review','raw_status':'warn'} for i in (1,2)]
        snapshot={'rule_set_id':'guarantee_personal','definition_hash':'definition-a','snapshot_hash':'rules-a',
            'rules':{'pg_bank_5':{'version':1,'content_hash':'rule-a','dependencies':[{'document_type':'PG_NOTE','field_key':'name'}],
                'source_mapping':{'source_definition':{'id':'pg_bank_5','description':'Current guarantee rule'}}}}}
        return task,findings,snapshot

    def test_scope_batches_and_reuse_ignore_other_subject_changes(self):
        task,findings,snapshot=self.context()
        with patch('app.business_review.c1_rule_review._source_rule',side_effect=AssertionError('Use frozen mapping')):
            batches=batch_rule_dependencies(findings,snapshot)
            self.assertNotEqual(batches[findings[0]['finding_id']]['group_id'],batches[findings[1]['finding_id']]['group_id'])
            before=basis(task,findings[0],'fixed-code',{},rule_snapshot=snapshot,batch_dependencies=batches[findings[0]['finding_id']])
            task.documents[1].fields['name']='Changed other person'
            after=basis(task,findings[0],'fixed-code',{},rule_snapshot=snapshot,batch_dependencies=batches[findings[0]['finding_id']])
            self.assertEqual(before,after)
            self.assertEqual(before['document_codes'],['D1'])
            task.documents[0].fields['name']='Changed current person'
            self.assertNotEqual(before,basis(task,findings[0],'fixed-code',{},rule_snapshot=snapshot,batch_dependencies=batches[findings[0]['finding_id']]))

    def test_privacy_and_definition_change_invalidate_reuse(self):
        task,findings,snapshot=self.context()
        first=basis(task,findings[0],'fixed-code',{},rule_snapshot=snapshot)
        task.association_data['_review_config']['privacy_enabled']=True
        second=basis(task,findings[0],'fixed-code',{},rule_snapshot=snapshot)
        self.assertNotEqual(first['hash'],second['hash'])
        snapshot['definition_hash']='definition-b'
        third=basis(task,findings[0],'fixed-code',{},rule_snapshot=snapshot)
        self.assertNotEqual(second['hash'],third['hash'])

    def test_retry_rejects_same_rule_hash_with_different_set_or_definition(self):
        task,_,snapshot=self.context()
        snapshot['review_model']='deepseek-v4.1-flash'
        request={'id':'request','stage':'review','input_version':'input','payload':{'rule_settings_snapshot':snapshot}}
        saved=NS(task_id=1,stage='review',input_version='input',job_id=1,payload=deepcopy(request['payload']))
        database=Mock();database.get.return_value=saved
        from app.execution.registry import current_job
        token=current_job.set({'job_id':1})
        try:
            with patch('app.execution.service.assert_current_execution'),patch('app.rule_management.service.capture_snapshot',return_value=deepcopy(snapshot)):
                _assert_save_retry(database,task,request)
            for change in ({'definition_hash':'other'},{'rule_set_id':'guarantee_corporate'}):
                with patch('app.execution.service.assert_current_execution'),patch('app.rule_management.service.capture_snapshot',return_value={**snapshot,**change}):
                    with self.assertRaisesRegex(ValueError,'INPUT_VERSION_CHANGED'):
                        _assert_save_retry(database,task,request)
        finally:current_job.reset(token)
        self.assertTrue(_same_snapshot({'snapshot_hash':'legacy'},{'snapshot_hash':'legacy'}))

    def test_guarantee_default_association_flag_does_not_require_payments(self):
        task,_,snapshot=self.context()
        task.association_confirmation_required=True;task.submitted_by=7;task.status=models.TaskStatus.PENDING
        task.task_code='GUARANTEE';task.needs_recheck=False
        database=Mock()
        with ExitStack() as stack:
            for name in ('eager_load_verifications','persist_working_values'):
                stack.enter_context(patch('app.business_review.execution.'+name))
            stack.enter_context(patch('app.business_review.execution.input_fingerprint',return_value='input'))
            stack.enter_context(patch('app.rule_management.service.capture_snapshot',return_value=snapshot))
            stack.enter_context(patch('app.business_review.subject_groups.subject_view',return_value={'subjects':[]}))
            stack.enter_context(patch('app.assistant_review_knowledge.freeze_review_knowledge',return_value={'snapshot_hash':'knowledge'}))
            stack.enter_context(patch('app.business_review.incremental.code_version',return_value='code'))
            accept=stack.enter_context(patch('app.business_review.execution.accept_execution',return_value=NS(id='new',owner_id=7)))
            stack.enter_context(patch('app.business_review.execution.get_execution',return_value={'state':'queued'}))
            enqueue_review(database,task,7)
            accept.assert_called_once()
        task.association_data={}
        with self.assertRaises(HTTPException):enqueue_review(database,task,7)

    def test_postgres_enum_extension_uses_actual_schema_and_all_new_values(self):
        connection=Mock();connection.dialect=dialect()
        connection.execute.return_value.mappings.return_value.first.return_value={'schema_name':'legacy_schema','type_name':'documenttype'}
        extend_document_types(connection)
        calls=[str(call.args[0]) for call in connection.execute.call_args_list][1:]
        self.assertTrue(any('"legacy_schema"."documenttype"' in sql and "'CGT_GUARANTEE'" in sql for sql in calls))
        self.assertTrue(any("'PG_REGISTRATION'" in sql for sql in calls))
        self.assertEqual(len(calls),len(models.DocumentType))
        self.assertTrue(all('ADD VALUE IF NOT EXISTS' in sql for sql in calls))

    def test_resume_scope_freezes_new_identity_and_rejects_changed_definition(self):
        from app.business_review.resume_failed import resume_scope, evaluate_failed
        task,_,snapshot=self.context()
        previous=NS(id=22,input_hash='same',findings=[{'c1_review':{'service_error':'failed'}}],
            decision_model={'rule_settings_snapshot':{'status':'recorded',
                'snapshot_hash':snapshot['snapshot_hash'],'rule_set_id':snapshot['rule_set_id'],
                'definition_hash':snapshot['definition_hash']}})
        with patch('app.business_review.service.input_fingerprint',return_value='same'):
            scope=resume_scope(previous,task)
            self.assertEqual(scope['definition_hash'],snapshot['definition_hash'])
            for change in ({'definition_hash':'new'},{'rule_set_id':'guarantee_corporate'}):
                with self.assertRaisesRegex(ValueError,'材料或规则已更新'):
                    evaluate_failed(task,previous,scope,{**snapshot,**change})
            previous.decision_model={'rule_settings_snapshot':{'status':'recorded','snapshot_hash':'legacy'}}
            legacy=resume_scope(previous,task)
            self.assertNotIn('definition_hash',legacy)
            self.assertNotIn('rule_set_id',legacy)


if __name__=='__main__':unittest.main()
