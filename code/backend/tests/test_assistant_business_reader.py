"""Real run-scoped callback, isolated SQLite; no external model or OCR calls."""
import json
import tempfile
import unittest
from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
from app import models
from app.assistant_models import AssistantRun
from app.assistant_collaboration import admit_run
from app.assistant_schemas import AssistantChatIn
from app.assistant_workspace import workspace_context
from app.business_review.service import input_fingerprint
from tests import test_assistant_workspace as workspace_baseline


class BusinessReaderTests(workspace_baseline.WorkspaceTests):
    # Reuse fixture helpers without rerunning unrelated inherited workspace tests.
    def test_business_workspace_without_office_attachment(self):
        _, headers = self.capability()
        response = self.execute(headers, action='read_business', section='directory')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['task_code'], 'REVIEWER-ONLY')
        self.assertEqual(response.json()['data']['documents']['total'], 0)

    def test_complete_results_history_events_and_character_continuation(self):
        self.upload()  # Allows old workspace to reach its existing results reader.
        with self.session_factory() as db:
            task = db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
            old = models.BusinessReviewRun(task_id=task.id, input_hash='old-input', status='needs_review',
                findings=[{'finding_id':'old-last', 'rule_id':'old', 'status':'fail',
                    'resolution':{'action':'approve_exception'}, 'previous_resolution':{'reason':'history'}}])
            db.add(old); db.flush(); self.old_run = old.id
            findings = [{'finding_id':f'f{i}', 'rule_id':f'r{i}', 'status':'needs_review',
                'requires_resolution':True, 'resolution_review_required':True,
                'previous_resolution':{'reason':'must retain'}, 'why':('长文' * 5000 if i == 24 else f'reason{i}')}
                for i in range(25)]
            current = models.BusinessReviewRun(task_id=task.id,input_hash=input_fingerprint(task),
                status='needs_review',findings=findings,decision_model={'status':'completed'})
            db.add(current); db.flush(); self.current_run=current.id
            db.add(models.BusinessReviewEvent(task_id=task.id,run_id=old.id,actor_id=self.reviewer_id,
                action='resolve',finding_id='old-last',detail={'previous_resolution':{'reason':'event history'}}))
            db.commit()
        _, headers = self.capability()
        page = self.execute(headers,action='read_business',section='results',start=20).json()
        self.assertEqual(page['total'],25)
        self.assertTrue(page['data'][0]['resolution_review_required'])
        self.assertEqual(page['data'][0]['previous_resolution']['reason'],'must retain')
        continuation=page['data'][-1]['continuation']
        parts=[]
        while True:
            chunk=self.execute(headers,action='read_business',**continuation).json()
            parts.append(chunk['text'])
            if chunk['next_offset'] is None: break
            continuation['offset']=chunk['next_offset']
        self.assertEqual(json.loads(''.join(parts))['why'],'长文'*5000)
        history=self.execute(headers,action='read_business',section='results',run_id=self.old_run).json()
        self.assertFalse(history['is_current'])
        self.assertEqual(history['data'][0]['finding_id'],'old-last')
        events=self.execute(headers,action='read_business',section='review_events',run_id=self.old_run).json()
        self.assertEqual(events['data'][0]['detail']['previous_resolution']['reason'],'event history')
        self.assertEqual(self.execute(headers,action='read_business',section='review_runs').json()['total'],2)

    def test_documents_last_field_working_value_and_long_field_reassembly(self):
        with self.session_factory() as db:
            task=db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
            for i in range(13):
                fields={f'field{k}':k for k in range(12)}
                fields['long']='合同条款'*2200
                fields['_parsing']={'fields':{'selected':{'status':'needs_review', 'final_value':'old',
                    'machine':{'effective_value':'AI工作值','value_origin':'ai','verification_status':'needs_review'}}}}
                fields['selected']='old'
                db.add(models.Document(task_id=task.id,doc_code=f'D{i}',type_code=models.DocumentType.FACILITY_LETTER,
                    fields=fields,field_sources={'selected':{'page':2,'bbox':[.1,.2,.3,.4]}}))
            db.commit()
        _,headers=self.capability()
        listing=self.execute(headers,action='read_business',section='documents',start=10).json()
        self.assertEqual(listing['total'],13);self.assertEqual(listing['data'][-1]['doc_code'],'D12')
        fields=self.execute(headers,action='read_business',section='documents',doc_code='D12',start=10).json()
        self.assertEqual(fields['fields']['selected'],'AI工作值')
        self.assertEqual(fields['field_decisions']['selected']['verification_status'],'needs_review')
        self.assertEqual(fields['field_sources']['selected']['page'],2)
        continuation=fields['fields']['long']['continuation'];parts=[]
        while True:
            chunk=self.execute(headers,action='read_business',**continuation).json();parts.append(chunk['text'])
            if chunk['next_offset'] is None:break
            continuation['offset']=chunk['next_offset']
        self.assertEqual(json.loads(''.join(parts))['value'],'合同条款'*2200)

    def test_no_review_or_stale_does_not_return_legacy_as_current(self):
        with self.session_factory() as db:
            task=db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
            db.add(models.CheckResult(task_id=task.id,rule_id='legacy',rule_name='旧结果',dimension='A',
                status=models.CheckStatus.PASS,why='不能冒充当前',suggestion=''))
            db.commit()
        _,headers=self.capability()
        fresh=self.execute(headers,action='read_business',section='results').json()
        self.assertEqual(fresh['data'],[]);self.assertEqual(fresh['review_status'],'not_run')
        with self.session_factory() as db:
            task=db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
            run=models.BusinessReviewRun(task_id=task.id,input_hash='stale',status='needs_review',
                findings=[{'finding_id':'old','status':'pass'}]);db.add(run);db.commit();run_id=run.id
        stale=self.execute(headers,action='read_business',section='results').json()
        self.assertEqual(stale['data'],[]);self.assertFalse(stale['is_current'])
        history=self.execute(headers,action='read_business',section='results',run_id=run_id).json()
        self.assertEqual(history['data'][0]['finding_id'],'old');self.assertFalse(history['is_current'])

    def test_first_request_task_binding_and_run_identity_remain_enforced(self):
        room=self.client.post('/api/assistant/v1/sessions',headers=self.reviewer_headers,json={}).json()['id']
        with self.session_factory() as db:
            user=db.get(models.User,self.reviewer_id);session=db.get(models.AssistantSession,room)
            run,_=admit_run(db,user,session,AssistantChatIn(content='全案',client_message_id='first-business'))
            self.assertIsNone(workspace_context(db,room,user.id,run.id))
            context=workspace_context(db,room,user.id,run.id,task_code='REVIEWER-ONLY')
            self.assertEqual(context['files'],[]);self.assertEqual(context['task_code'],'REVIEWER-ONLY')
            self.assertIsNone(workspace_context(db,room,self.other_id,run.id,task_code='REVIEWER-ONLY'))
            headers={'Authorization':'Bearer '+context['token']}
            # The callback cannot use an uncommitted model-supplied task selector.
            self.assertEqual(self.execute(headers,action='read_business',section='directory',task_code='REVIEWER-ONLY').status_code,422)
            session.task_code='REVIEWER-ONLY';db.commit()
        self.assertEqual(self.execute(headers,action='read_business',section='directory').status_code,200)
        with self.session_factory() as db:
            run=db.get(AssistantRun,run.id);run.status='completed';db.commit()
        self.assertEqual(self.execute(headers,action='read_business',section='directory').status_code,403)

    def test_history_directory_and_events_last_page_are_task_bound(self):
        with self.session_factory() as db:
            task=db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
            for i in range(13):
                run=models.BusinessReviewRun(task_id=task.id,input_hash=f'history{i}',status='needs_review',
                    findings=[{'finding_id':f'history-last{i}','status':'needs_review',
                        'resolution_review_required':True,'previous_resolution':{'reason':f'old{i}'}}])
                db.add(run);db.flush()
                db.add(models.BusinessReviewEvent(task_id=task.id,run_id=run.id,actor_id=self.reviewer_id,
                    action='resolve',reason=f'event{i}',detail={'reason':'长事件'*2300 if i==12 else ''}))
            foreign=models.ReviewTask(task_code='FOREIGN-READER',borrower='Other',drawdown_currency='USD',
                drawdown_amount=1,submitted_by=self.operator_id);db.add(foreign);db.flush()
            foreign_run=models.BusinessReviewRun(task_id=foreign.id,input_hash='foreign',status='needs_review',findings=[])
            db.add(foreign_run);db.commit();foreign_id=foreign_run.id
        _,headers=self.capability()
        directory=self.execute(headers,action='read_business',section='directory').json()['data']
        self.assertEqual(directory['review_runs']['total'],13);self.assertEqual(directory['review_events']['total'],13)
        runs=self.execute(headers,action='read_business',section='review_runs',start=10).json()
        self.assertEqual(runs['total'],13);self.assertEqual(len(runs['data']),3);self.assertIsNone(runs['next_start'])
        last_id=runs['data'][-1]['run_id']
        history=self.execute(headers,action='read_business',section='results',run_id=last_id).json()
        self.assertEqual(history['data'][0]['previous_resolution']['reason'],'old12')
        events=self.execute(headers,action='read_business',section='review_events',start=10).json()
        continuation=events['data'][-1]['continuation'];parts=[]
        while True:
            chunk=self.execute(headers,action='read_business',**continuation).json();parts.append(chunk['text'])
            if chunk['next_offset'] is None:break
            continuation['offset']=chunk['next_offset']
        self.assertEqual(json.loads(''.join(parts))['detail']['reason'],'长事件'*2300)
        self.assertEqual(self.execute(headers,action='read_business',section='results',run_id=foreign_id).status_code,422)

    def test_real_pdf_text_and_stored_whole_ocr_without_model_calls(self):
        from tests.test_assistant_consultation import pdf_bytes
        from app.parsing.cache import file_digest
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'original.pdf'
            path.write_bytes(pdf_bytes(['ORIGINAL PAGE ONE','']));digest=file_digest(path)
            with self.session_factory() as db:
                task=db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
                receipt={'run_id':'a'*32,'source_sha256':digest,'fields':{'amount':{'machine':{'candidates':[
                    {'evidence':[{'page':2,'block_id':'p2b0','text':'partial amount 10','method':'textin_sdk'}]}]}}}}
                db.add(models.Document(task_id=task.id,doc_code='SCAN',type_code=models.DocumentType.FACILITY_LETTER,
                    pdf_file='/uploads/test/original.pdf',fields={'amount':10,'_parsing':receipt}))
                execution=models.ExecutionRequest(id='a'*32,owner_id=task.submitted_by,stage='parse',batch_id='scan',
                    input_version='v1',idempotency_key='scan',job_id=1,payload={},result={'documents':[
                    {'source_sha256':digest,'ocr_text_pages':[{'page':2,'method':'stored_ocr', 'issues':[],
                      'text':'FULL SCANNED PAGE including text not linked to any field'}]}]})
                db.add(execution);db.commit()
            _,headers=self.capability()
            with patch('app.business_review.adapter.document_path',return_value=path):
                original=self.execute(headers,action='read_business',section='document_text',doc_code='SCAN').json()
                self.assertEqual(original['document_source'],'current_task_document')
                self.assertEqual([row['page'] for row in original['data']],[1,2])
                self.assertIn('ORIGINAL PAGE ONE',original['data'][0]['text'])
                self.assertIn('not linked to any field',original['data'][1]['text'])
                self.assertNotIn('partial amount',str(original['data']))
                with self.session_factory() as db:
                    execution=db.get(models.ExecutionRequest,'a'*32);execution.result={'documents':[]};db.commit()
                partial=self.execute(headers,action='read_business',section='document_text',doc_code='SCAN',page=2).json()
                self.assertEqual(partial['coverage'],'partial')
                self.assertIn('partial amount',partial['data'][0]['text'])
                self.assertTrue(partial['notices'])
                missing=self.execute(headers,action='read_business',section='document_text',doc_code='SCAN',page=99).json()
                self.assertEqual(missing['data'],[]);self.assertTrue(missing['notices'])
                with self.session_factory() as db:
                    document=db.query(models.Document).filter_by(doc_code='SCAN').one()
                    document.fields={'_parsing':{'run_id':'a'*32,'source_sha256':digest}}
                    execution=db.get(models.ExecutionRequest,'a'*32)
                    execution.result={'documents':[{'source_sha256':digest,'ocr_text_pages':[
                        {'page':2,'method':'stored_ocr','text':'','issues':[]}]}]};db.commit()
                uncovered=self.execute(headers,action='read_business',section='document_text',doc_code='SCAN').json()
                self.assertEqual(uncovered['page_count'],2)
                self.assertEqual(uncovered['missing_pages'],[2])
                self.assertEqual(uncovered['coverage'],'partial');self.assertTrue(uncovered['notices'])

    def test_old_scan_uses_existing_hash_bound_full_text_cache(self):
        from tests.test_assistant_consultation import pdf_bytes
        from app.parsing.cache import file_digest
        from app.parsing.config import ParserSettings
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'old.pdf'
            path.write_bytes(pdf_bytes(['ORIGINAL NATIVE PAGE','']));digest=file_digest(path)
            cache=root/'cache'/'original_text';cache.mkdir(parents=True)
            literal='OLD FULL OCR INCLUDING UNLINKED PARAGRAPH\n'+'全页文字'*10500
            record={'schema':'original-text/1','source_sha256':digest,'page_count':2,
                    'source_kind':'stored_full_ocr','source_cache_sha256':'f'*64,
                    'pages':[{'page':1,'method':'stored_ocr','text':'OCR MUST NOT REPLACE NATIVE','issues':[]},
                             {'page':2,'method':'stored_ocr','text':literal,'issues':[]}]}
            target=cache/(digest+'.json');target.write_text(json.dumps(record,ensure_ascii=False),encoding='utf-8')
            with self.session_factory() as db:
                task=db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
                receipt={'source_sha256':digest,'fields':{'amount':{'machine':{'candidates':[{'evidence':[
                    {'page':2,'block_id':'p2b0','text':'partial only','method':'textin_sdk'}]}]}}}}
                db.add(models.Document(task_id=task.id,doc_code='OLD',type_code=models.DocumentType.FACILITY_LETTER,
                    pdf_file='/uploads/test/old.pdf',fields={'_parsing':receipt}));db.commit()
            _,headers=self.capability()
            settings=ParserSettings(_env_file=None,result_cache_dir=str(root/'cache'))
            with patch('app.business_review.adapter.document_path',return_value=path), \
                 patch('app.parsing.config.get_settings',return_value=settings):
                response=self.execute(headers,action='read_business',section='document_text',doc_code='OLD').json()
                self.assertEqual(response['coverage'],'available_pages',response)
                self.assertEqual(response['missing_pages'],[])
                def content(item):
                    if 'continuation' not in item:return item
                    cursor=item['continuation'];parts=[]
                    while True:
                        fragment=self.execute(headers,action='read_business',**cursor).json();parts.append(fragment['text'])
                        if fragment['next_offset'] is None:break
                        cursor={**cursor,'offset':fragment['next_offset']}
                    return json.loads(''.join(parts))
                rows=[content(item) for item in response['data']]
                self.assertGreater(response['total'],10)
                while response['next_start'] is not None:
                    response=self.execute(headers,action='read_business',section='document_text',doc_code='OLD',
                                          start=response['next_start']).json()
                    rows.extend(content(item) for item in response['data'])
                self.assertIn('ORIGINAL NATIVE PAGE',rows[0]['text'])
                self.assertNotIn('OCR MUST NOT REPLACE NATIVE',str(rows))
                self.assertEqual(''.join(row['text'] for row in rows if row['page']==2),literal)
                self.assertTrue(all('完整OCR缓存' in row['source'] for row in rows if row['page']==2))
                record['source_sha256']='0'*64;target.write_text(json.dumps(record),encoding='utf-8')
                mismatched=self.execute(headers,action='read_business',section='document_text',doc_code='OLD').json()
                self.assertEqual(mismatched['coverage'],'partial')
                self.assertIn('partial only',str(mismatched['data']))
                self.assertNotIn('OLD FULL OCR',str(mismatched['data']))
                record['source_sha256']=digest;record['page_count']=3
                target.write_text(json.dumps(record),encoding='utf-8')
                wrong_count=self.execute(headers,action='read_business',section='document_text',doc_code='OLD').json()
                self.assertEqual(wrong_count['coverage'],'partial')
                record['page_count']=2;record['pages'][1]['text_origin']='model_transcription'
                target.write_text(json.dumps(record),encoding='utf-8')
                model=self.execute(headers,action='read_business',section='document_text',doc_code='OLD').json()
                self.assertEqual(model['coverage'],'partial');self.assertNotIn('OLD FULL OCR',str(model['data']))
                del record['pages'][1]['text_origin'];record['pages'][1]['text']=''
                target.write_text(json.dumps(record),encoding='utf-8')
                empty=self.execute(headers,action='read_business',section='document_text',doc_code='OLD').json()
                self.assertIn('partial only',str(empty['data']))
                path.write_bytes(pdf_bytes(['REPLACED ORIGINAL','']))
                changed=self.execute(headers,action='read_business',section='document_text',doc_code='OLD').json()
                self.assertEqual(changed['missing_pages'],[2])
                self.assertNotIn('partial only',str(changed['data']))


# unittest collects inherited test_* methods; keep this suite focused.
for _name in dir(workspace_baseline.WorkspaceTests):
    if _name.startswith('test_'):
        setattr(BusinessReaderTests, _name, None)


class PostgresReaderWindowsTests(unittest.TestCase):
    def test_explicit_field_cursor_does_not_switch_to_first_field(self):
        from app.assistant_business_reader import _pg_documents
        row={'id':4,'doc_code':'FOL','type_code':'FACILITY_LETTER','pdf_file':'a.pdf',
             'field_names':['amount','clauses']}
        calls=[]
        def characters(db,expression,from_sql,params,operation):
            calls.append(params['field_key'])
            return {'field_key':'*','text':'下一片','next_offset':8000,'offset':4000}
        operation={'section':'documents','doc_code':'FOL','field_key':'clauses','offset':4000}
        with patch('app.assistant_business_reader._pg_rows',return_value=[row]), \
             patch('app.assistant_business_reader._pg_chars',side_effect=characters):
            response=_pg_documents(None,SimpleNamespace(id=1),operation,{},dict(operation))
            self.assertEqual(response['field_key'],'clauses')
            operation.update(field_key=response['field_key'],offset=response['next_offset'])
            _pg_documents(None,SimpleNamespace(id=1),operation,{},dict(operation))
        self.assertEqual(calls,['clauses','clauses'])

    def test_history_metadata_and_decision_cursor_keep_selected_run(self):
        from app.assistant_business_reader import _read_postgres
        latest={'run_id':9,'input_hash':'current','saved_status':'ready','created_at':None,'total_findings':2}
        old={**latest,'run_id':3,'input_hash':'old'}
        def rows(db,sql,params):
            if 'OFFSET :start LIMIT 1' in sql:return [{'id':3}]
            return [old if params.get('run_id')==3 else latest]
        chars={'field_key':'*','text':'part','next_offset':4000}
        with patch('app.assistant_business_reader._pg_rows',side_effect=rows), \
             patch('app.business_review.read_digest.input_digest_for_display',return_value='current'), \
             patch('app.assistant_business_reader._pg_chars',return_value=chars):
            response=_read_postgres(None,SimpleNamespace(id=1,task_code='T',status='in_review'),
                {'section':'review_runs','field_key':'decision_model','start':0})
        self.assertEqual(response['run_id'],3)
        self.assertFalse(response['is_current']);self.assertFalse(response['is_latest'])
        self.assertEqual(response['review_status'],'historical')
        self.assertEqual(response['field_key'],'decision_model')

    def test_selected_field_projection_retains_machine_null_and_bound_human(self):
        from app.assistant_business_reader import _pg_project_field
        from app.business_review.verifications import _binding
        row={'id':4,'doc_code':'FOL','type_code':'FACILITY_LETTER','pdf_file':'a.pdf'}
        context={'field_key':'amount','stored_value':15,'source':{'page':1},
            'receipt':{'run_id':'r','source_sha256':'h','schema_version':'v'},
            'import_audit':{'status':'needs_review','final_value':15,'machine':{'revision':2}},
            'current_audit':{'status':'needs_review','final_value':15,'machine':{'effective_value':None,'revision':3}},
            'edits':[],'verifications':[]}
        self.assertIsNone(_pg_project_field(row,context)['value'])
        doc=SimpleNamespace(fields={'amount':15,'_parsing':{**context['receipt'],'fields':{'amount':context['import_audit']}}},
                            field_sources={'amount':context['source']},pdf_file='a.pdf')
        human=deepcopy(context)
        human['verifications']=[{'id':7,'field_key':'amount','status':'confirmed','binding':_binding(doc,'amount')}]
        result=_pg_project_field(row,human)
        self.assertEqual(result['value'],15)
        self.assertEqual(result['field_decision']['value_origin'],'human')
        self.assertEqual(result['field_decision']['verification_status'],'confirmed')
        human['stored_value']=20  # stale human binding must not overrule machine
        human['import_audit']['final_value']=20;human['current_audit']['final_value']=20
        self.assertIsNone(_pg_project_field(row,human)['value'])

    def test_finding_projection_preserves_blocker_and_conservative_reference(self):
        from app.assistant_business_reader import _finding_projection
        original={'finding_id':'last','rule_id':'FACILITY_APPLICABILITY','status':'needs_review',
                  'rule_revision':{'revision':2},'resolution_review_required':True,
                  'evidence_refs':[{'text':'quote','page':2,'bbox':[0,0,1,1]}]}
        result=_finding_projection(original)
        self.assertTrue(result['completion_blocked_reason'])
        self.assertTrue(result['resolution_blocked_reason'])
        self.assertEqual(result['rule_version_status'],'recorded')
        self.assertEqual(result['evidence_refs'][0]['verification_status'],'unknown')
        self.assertNotIn('page',result['evidence_refs'][0])
        self.assertEqual(original['evidence_refs'][0]['page'],2)
