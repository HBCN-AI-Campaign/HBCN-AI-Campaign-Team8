"""Synthetic transport/source contracts, never real model quality or business PDF rendering."""
from contextlib import nullcontext
from copy import deepcopy
import hashlib
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx
from PIL import Image

from app.parsing.config import ParserSettings
from app.parsing.contracts import Page, ParseError
from app.parsing.pipeline import field_resolution_definitions, _field_resolution_basis
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing import selective_visual as visual
from app.parsing.preprocess import render_selected_pages
from tests.test_parsing_definition_reuse import fixture, answer, refresh_functions


class SelectiveRefreshTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect','socket.socket.connect_ex','socket.create_connection',
                       'subprocess.Popen','pypdfium2.PdfDocument',
                       'app.parsing.providers.TextInSdkProvider._parse',
                       'app.parsing.providers.PaddleHttpProvider.analyze'):
            guard=patch(target,side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start();self.addCleanup(guard.stop)
        folder=TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.root=Path(folder.name);self.path=self.root/'original.pdf'
        self.path.write_bytes(b'controlled-source-not-a-real-business-pdf')
        self.digest=hashlib.sha256(self.path.read_bytes()).hexdigest()
        root=patch('app.config.UPLOAD_DIR',self.root);root.start();self.addCleanup(root.stop)
        self.cfg=ParserSettings(_env_file=None,vision_base_url='https://offline.invalid/v1',
            vision_api_key='offline',vision_model='qwen3.8-flash',vision_image_enabled=True)
        self.task,self.receipt=fixture()
        self.receipt['documents'][0].update(source_sha256=self.digest,page_count=4)
        for name in ('_parsing','_parsing_current'):
            self.task.documents[0].fields[name]['source_sha256']=self.digest
        self.functions=refresh_functions()
        self.functions['_native_source_pages']=lambda *args:([],[])
        self.render_calls=[];self.wires=[];self.sdk=[];self.fail_page=None
        def render(path,numbers,cfg):
            self.render_calls.append(list(numbers));pages=[];issues=[]
            for n in numbers:
                if n==self.fail_page:
                    issues.append(dict(page=n,code='CONTROLLED_PAGE_FAILURE'));continue
                image=Image.new('RGB',(40,60),(n,1,2));buffer=BytesIO()
                image.save(buffer,format='PNG')
                pages.append(Page(n,40,60,buffer.getvalue()))
            return pages,issues
        self.render=render
        def transport(request):
            wire=json.loads(request.content);self.wires.append(wire)
            data=json.loads(wire['messages'][1]['content'][0]['text'])
            self.assertTrue(data['image_only'])
            self.assertTrue(all(not p['blocks'] and not p['checkbox_objects'] for p in data['pages']))
            if 'field' in data:
                self.assertEqual(data['field']['key'],'borrowers')
                n=data['focus_page']
                row=dict(name='Synthetic Legal Company',short_name='SLC',cell_sources={
                    'name':dict(raw_value='Synthetic Legal Company',page=n,block_ids=['made-up-id']),
                    'short_name':dict(raw_value='SLC',page=n,block_ids=[])})
                result=dict(records=[row],complete=True)
            else:
                self.assertIn([s['key'] for s in data['fields']],[['commitment'],['interest_rate']])
                n=data['pages'][0]['page']
                result=dict(fields=[dict(key=data['fields'][0]['key'],value='synthetic selected condition',
                    raw_value='synthetic selected condition',page=n,block_ids=['forged'],
                    bbox=[.1,.1,.9,.9],visual_state='clear')])
            return httpx.Response(200,json=dict(choices=[dict(finish_reason='stop',
                message=dict(content=json.dumps(result)))],usage=dict(prompt_tokens=4,completion_tokens=3)))
        client=httpx.Client(transport=httpx.MockTransport(transport));self.addCleanup(client.close)
        self.provider=OpenAICompatibleVisionProvider(self.cfg,client=client)
        self.real_refresh=visual.refresh_visual_sources
        def refresh(*args,**kwargs):
            return self.real_refresh(*args,**kwargs,cfg=self.cfg,render=self.render,semantic=self.provider)
        seam=patch('app.parsing.selective_visual.refresh_visual_sources',side_effect=refresh)
        seam.start();self.addCleanup(seam.stop)

    def execute(self,task=None,receipt=None,fail_sdk=False):
        def runner(operation,payload):
            self.assertEqual(operation,'field_resolution');self.sdk.append(deepcopy(payload))
            if fail_sdk:raise RuntimeError('controlled SDK failure')
            return dict(items=[answer(i['id'],[{'name':'Synthetic Legal Company'}]
                if i['definition']['key']=='borrowers' else 'new synthetic condition'
                if i['definition']['key'] in {'commitment','interest_rate'} else None) for i in payload['items']],model_trace=[])
        return self.functions['_resolve_cached_result'](task or self.task,receipt or self.receipt,'same-version',runner)

    def apply(self,result,task=None):
        task=task or self.task
        for bound,doc in zip(task.documents,result['documents']):
            self.functions['apply_document'](bound,doc,actor_id=1,
                resolution=result['field_resolution'],resolve_with_ai=True)

    def commitment(self):
        definitions=field_resolution_definitions('DRAWDOWN_INSTRUCTION')
        fields=[];audits={};values={}
        for key,definition in definitions.items():
            value='old condition' if key=='commitment' else None
            machine=dict(key=key,label=key,data_type=definition['data_type'],required=False,kind='text',
                value=value,effective_value=value,status='accepted' if value else 'needs_review',
                verification_status='needs_review',value_origin='ai',method='sdk_field_resolution',
                ai_resolution=answer('DRAW:'+key,value),ai_resolution_applied=True,candidates=[],issues=[])
            if key=='commitment':
                machine['candidates']=[dict(page=99,raw_value='old model answer must not select page',
                    evidence=[dict(block_id='raw-source',page=2,text='immutable printed condition',
                        bbox=[.1,.2,.8,.3],method='textin_sdk',score=None)])]
            audits[key]=dict(machine=deepcopy(machine),status=machine['status'],final_value=value)
            fields.append(deepcopy(machine));values[key]=value
        imported=dict(source_doc_code='DRAW',source_sha256=self.digest,run_id='run',fields=audits)
        bound=SimpleNamespace(id=2,doc_code='DRAW',type_code='DRAWDOWN_INSTRUCTION',
            pdf_file='uploads/original.pdf',field_sources={},field_verifications=[],
            fields={**values,'_parsing':deepcopy(imported),'_parsing_current':deepcopy(imported)})
        doc=dict(doc_code='DRAW',type_code=bound.type_code,source_sha256=self.digest,
                 pdf_file=bound.pdf_file,page_count=4,fields=fields)
        for layer in ('_parsing','_parsing_current'):
            # Only commitment is stale in this fixture; keep other revised
            # definitions current so they do not create unrelated pending work.
            for key,definition in definitions.items():
                if key != 'commitment' and definition.get('semantic_revision'):
                    machine=bound.fields[layer]['fields'][key]['machine']
                    machine['ai_resolution_basis']=_field_resolution_basis(doc,machine,definition)
        return SimpleNamespace(id=9,documents=[bound]),dict(documents=[doc])

    def test_borrowers_only_new_image_sources_reach_sdk_and_persist_reuse(self):
        original=deepcopy(self.task.documents[0].fields['_parsing'])
        receipt=deepcopy(self.receipt)
        result=self.execute();self.assertEqual(len(self.wires),1)
        self.assertEqual(self.render_calls,[[1,2]])
        sent=next(f for f in self.sdk[0]['documents'][0]['fields'] if f['key']=='borrowers')
        source=sent['row_results'][-1]['cells']['name']['sources'][0]
        self.assertEqual(source['method'],'vision_image');self.assertIsNone(source['bbox'])
        self.assertIsNone(source['block_id']);self.assertEqual(source['text_origin'],'model_transcription')
        self.assertEqual(len(source['image_sha256']),64)
        self.assertEqual(sent['selective_visual']['ocr_sources'][0]['method'],'textin_sdk')
        self.assertNotIn('OLD_SDK_REASON',json.dumps(self.sdk))
        self.apply(result);before=deepcopy(self.task.documents[0].fields['_parsing_current'])
        again=self.execute();self.assertEqual(len(self.wires),1);self.assertEqual(len(self.render_calls),1)
        self.assertEqual(again['field_resolution']['attempted_ids'],[])
        self.apply(again)
        self.assertEqual(self.task.documents[0].fields['_parsing_current'],before)
        self.assertEqual(self.task.documents[0].fields['_parsing'],original)
        self.assertEqual(self.receipt,receipt)

    def test_commitment_settled_sdk_still_reads_pixels_and_sources_do_not_choose_model_page(self):
        task,receipt=self.commitment();old=deepcopy(task)
        result=self.execute(task,receipt)
        self.assertEqual(self.render_calls,[[1,2,3]])
        self.assertEqual(len(self.wires),1)
        sent=next(f for f in self.sdk[0]['documents'][0]['fields'] if f['key']=='commitment')
        candidate=sent['candidates'][-1]
        self.assertEqual(candidate['verification'],'pixels_without_regional_ocr')
        self.assertFalse(candidate['ocr_sources_in_visual_request'])
        self.assertTrue(all(s['method']=='vision_image' and s['bbox'] is None for s in candidate['evidence']))
        self.assertIsNone(candidate['source'])
        self.assertNotIn('old model answer',json.dumps(self.wires))
        self.apply(result,task);self.execute(task,receipt)
        self.assertEqual(len(self.wires),1);self.assertEqual(len(self.render_calls),1)
        self.assertEqual(old.documents[0].fields['_parsing'],task.documents[0].fields['_parsing'])

    def rate(self):
        task,receipt=self.commitment()
        def render(path,numbers,cfg):
            self.render_calls.append(list(numbers));pages=[]
            for n in numbers:
                buffer=BytesIO();Image.new('RGB',(400,600),'white').save(buffer,format='PNG')
                pages.append(Page(n,400,600,buffer.getvalue()))
            return pages,[]
        self.render=render
        bound=task.documents[0]
        for layer in ('_parsing','_parsing_current'):
            audit=bound.fields[layer]['fields']
            rate=audit['interest_rate']['machine']
            rate.update(deepcopy(audit['commitment']['machine']),key='interest_rate')
            rate['candidates'][0]['evidence']=[dict(block_id=f'source-{n}-{i}',page=n,
                text='synthetic original option group',bbox=box,method='textin_sdk',score=None)
                for n,i,box in [(1,0,[.1,.1,.8,.2]),(2,0,[.2,.2,.8,.3]),(2,1,[.2,.5,.8,.6])]]
            audit['interest_rate']['final_value']='old condition'
            audit['commitment']['machine'].update(value=None,effective_value=None,
                ai_resolution=answer('DRAW:commitment',None))
        bound.fields['interest_rate']='old condition';bound.fields['commitment']=None
        for field in receipt['documents'][0]['fields']:
            key=field['key']
            field.clear();field.update(deepcopy(bound.fields['_parsing']['fields'][key]['machine']))
        return task,receipt

    def test_rate_new_pixels_replace_old_work_then_reuse_without_duplicate_context_calls(self):
        self.cfg.selective_visual_call_budget=1
        task,receipt=self.rate();bound=task.documents[0]
        original=deepcopy(bound.fields['_parsing'])
        result=self.execute(task,receipt)
        self.assertEqual(len(self.wires),1)
        sent=next(f for f in self.sdk[0]['documents'][0]['fields'] if f['key']=='interest_rate')
        self.assertEqual(sent['selective_visual']['attempts'][0]['context_pages'],[1,2])
        self.assertEqual(len(sent['selective_visual']['attempts'][0]['regions']),1)
        self.assertNotIn('old condition',json.dumps(self.wires))
        self.apply(result,task)
        self.assertEqual(bound.fields['interest_rate'],'new synthetic condition')
        self.assertEqual(bound.fields['_parsing'],original)
        self.execute(task,receipt)
        self.assertEqual(len(self.wires),1);self.assertEqual(len(self.sdk),1)

    def test_rate_excess_request_groups_and_zero_budget_do_no_visual_work(self):
        for pages_per_call,budget in ((1,1),(2,0)):
            with self.subTest(pages_per_call=pages_per_call,budget=budget):
                self.cfg.max_vision_pages_per_call=pages_per_call
                self.cfg.selective_visual_call_budget=budget
                task,receipt=self.rate()
                result=self.execute(task,receipt)
                self.assertEqual(self.wires,[])
                self.assertEqual(self.render_calls,[])
                item=next(i for i in self.sdk[-1]['items'] if i['id']=='DRAW:interest_rate')
                self.assertIn('VISUAL_SOURCE_CALL_BUDGET_EXCEEDED',item['gaps'])
                self.assertIn('DRAW:interest_rate',result['field_resolution']['attempted_ids'])

    def test_disabling_regional_ocr_does_not_disable_existing_source_visual_read(self):
        self.cfg.regional_retry_pages=0
        task,receipt=self.rate()
        self.execute(task,receipt)
        self.assertEqual(len(self.wires),1)
        self.assertEqual(self.render_calls,[[1,2]])
        rate=next(f for f in self.sdk[0]['documents'][0]['fields'] if f['key']=='interest_rate')
        self.assertEqual(rate['selective_visual']['status'],'completed')
        self.assertEqual(self.cfg.regional_retry_pages,0)

    def test_revised_rate_definition_retries_legacy_null_but_keeps_other_current_null(self):
        task,receipt=self.commitment();bound=task.documents[0]
        for layer in ('_parsing','_parsing_current'):
            audit=bound.fields[layer]['fields']
            rate=audit['interest_rate']['machine']
            rate['candidates']=deepcopy(audit['commitment']['machine']['candidates'])
            rate.pop('ai_resolution_basis')
            audit['commitment']['machine'].update(value=None,effective_value=None,
                ai_resolution=answer('DRAW:commitment',None))
        for field in receipt['documents'][0]['fields']:
            key=field['key'];field.clear()
            field.update(deepcopy(bound.fields['_parsing']['fields'][key]['machine']))
        result=self.execute(task,receipt)
        self.assertEqual(len(self.wires),1)
        self.assertEqual([item['id'] for item in self.sdk[0]['items']],['DRAW:interest_rate'])
        self.assertIn('DRAW:interest_rate',result['field_resolution']['applied_ids'])

    def test_definition_prompt_and_true_source_changes_reexecute_but_old_ai_page_does_not(self):
        result=self.execute();self.apply(result)
        imported=self.task.documents[0].fields['_parsing']['fields']['borrowers']['machine']
        imported['original']={'page':88};imported['ai_resolution']['page']=77
        self.execute();self.assertEqual(len(self.wires),1)
        revised_prompt=visual.RECORDS_PROMPT+' synthetic new instruction'
        with patch.object(visual,'RECORDS_PROMPT',revised_prompt), \
             patch('app.parsing.providers.RECORDS_PROMPT',revised_prompt):
            updated=self.execute();self.assertEqual(len(self.wires),2);self.apply(updated)
            self.assertIn('synthetic new instruction',self.wires[-1]['messages'][0]['content'])
            self.execute();self.assertEqual(len(self.wires),2)
            definitions=field_resolution_definitions('FACILITY_LETTER')
            definitions['borrowers']['note']+=' new question'
            with patch('app.parsing.pipeline.field_resolution_definitions',return_value=definitions):
                updated=self.execute();self.assertEqual(len(self.wires),3);self.apply(updated)
                self.execute();self.assertEqual(len(self.wires),3)
                imported=self.task.documents[0].fields['_parsing']['fields']['borrowers']['machine']
                imported['row_results'][0]['cells']['source_column']['sources'][0]['text']+=' changed original block'
                self.execute();self.assertEqual(len(self.wires),4)

    def test_successful_pixels_are_reused_after_sdk_failure(self):
        result=self.execute(fail_sdk=True);old=deepcopy(self.task.documents[0].fields['borrowers'])
        self.apply(result);self.assertEqual(self.task.documents[0].fields['borrowers'],old)
        self.execute();self.assertEqual(len(self.wires),1);self.assertEqual(len(self.render_calls),1)
        self.assertEqual(len(self.sdk),2)

    def test_render_failure_keeps_work_other_field_continues_and_retry_is_possible(self):
        self.fail_page=1;old=deepcopy(self.task.documents[0].fields['borrowers'])
        result=self.execute();self.assertEqual(self.wires,[])
        # Currency, lender scope, obligation and interest-period decisions need current definitions.
        # Identify the failing field by ID, independently of SDK item order.
        items={item['id']:item for item in self.sdk[0]['items']}
        self.assertEqual(set(items),{'FOL:allowed_currencies','FOL:utilization_currency','FOL:lender_branch',
                                    'FOL:commitment','FOL:interest_period',
                                    'FOL:borrowers','FOL:facility_terms'})
        self.assertEqual({key for key,item in items.items()
                          if 'VISUAL_SOURCE_RENDER_FAILED' in item['gaps']},{'FOL:borrowers'})
        self.assertEqual(result['field_resolution']['errors'],[])
        sent=next(f for f in self.sdk[0]['documents'][0]['fields'] if f['key']=='borrowers')
        self.assertIn('selective_visual_attempt',sent)
        # Visual failure alone leaves the task unchanged; SDK owns new values.
        self.assertEqual(self.task.documents[0].fields['borrowers'],old)
        self.apply(result)
        again=self.execute();self.assertEqual(again['field_resolution']['attempted_ids'],[])
        self.assertEqual(len(self.sdk),1)
        self.fail_page=None;self.execute();self.assertEqual(len(self.wires),1)

    def test_visual_and_sdk_failures_preserve_existing_work_and_remain_retryable(self):
        self.fail_page=1;old=deepcopy(self.task.documents[0].fields['borrowers'])
        result=self.execute(fail_sdk=True)
        self.assertIn('FOL:borrowers',result['field_resolution']['attempted_ids'])
        self.apply(result);self.assertEqual(self.task.documents[0].fields['borrowers'],old)
        self.fail_page=None;self.execute();self.assertEqual(len(self.wires),1)

    def test_model_failure_keeps_work_and_independent_document_continues(self):
        task,receipt=self.commitment()
        self.task.documents.extend(task.documents);self.receipt['documents'].extend(receipt['documents'])
        self.provider.extract_records=Mock(side_effect=ParseError('CONTROLLED_MODEL_FAILURE'))
        old=deepcopy(self.task.documents[0].fields['borrowers'])
        result=self.execute();self.apply(result)
        self.assertEqual(self.task.documents[0].fields['borrowers'],[{'name':'Synthetic Legal Company'}])
        payload=next(p for p in self.sdk if p['source_scope']['doc_code']=='FOL')
        self.assertEqual({item['id'] for item in payload['items']
                          if 'SELECTIVE_VISUAL_FAILED' in item['gaps']},{'FOL:borrowers'})
        self.assertIn('FOL:borrowers',result['field_resolution']['attempted_ids'])
        independent=next(i for p in self.sdk for i in p['items'] if i['id']=='DRAW:commitment')
        self.assertNotIn('SELECTIVE_VISUAL_FAILED',independent['gaps'])

    def test_human_null_and_successful_ai_null_do_no_image_work(self):
        self.task.documents[0].fields['_field_edits']=[dict(field_key='borrowers')]
        self.task.documents[0].fields['borrowers']=None
        self.execute();self.assertEqual(self.render_calls,[])
        self.task,self.receipt=self.commitment()
        current=self.task.documents[0].fields['_parsing_current']['fields']['commitment']
        current['machine'].update(value=None,effective_value=None,ai_resolution=answer('DRAW:commitment',None))
        current['final_value']=None;self.task.documents[0].fields['commitment']=None
        self.execute();self.assertEqual(self.render_calls,[])

    def test_missing_real_index_does_not_use_old_answers_or_scan_document(self):
        task,receipt=self.commitment()
        machine=task.documents[0].fields['_parsing']['fields']['commitment']['machine']
        machine['candidates'][0]['evidence'][0].update(method='vision_image',text_origin='model_transcription')
        task.documents[0].fields['_parsing_current']['fields']['commitment']['machine']['ai_resolution_basis']={'input_sha256':'stale'}
        result=self.execute(task,receipt)
        self.assertEqual(self.render_calls,[]);self.assertEqual(self.wires,[])
        self.assertEqual([i['id'] for i in self.sdk[0]['items']],['DRAW:commitment'])
        self.assertIn('VISUAL_SOURCE_PAGES_UNAVAILABLE',self.sdk[0]['items'][0]['gaps'])
        self.assertEqual(result['field_resolution']['errors'],[])
        sent=next(f for f in self.sdk[0]['documents'][0]['fields'] if f['key']=='commitment')
        self.assertEqual(sent['selective_visual_attempt']['issues'][0]['code'],'VISUAL_SOURCE_PAGES_UNAVAILABLE')
        original=next(f for f in receipt['documents'][0]['fields'] if f['key']=='commitment')
        self.assertEqual(sent['candidates'],original['candidates'])
        self.apply(result,task);again=self.execute(task,receipt)
        self.assertEqual(again['field_resolution']['attempted_ids'],[])
        self.assertEqual(len(self.sdk),1)

    def test_failed_new_attempt_retains_successful_source_and_does_not_invalidate_sdk(self):
        result=self.execute();self.apply(result)
        old=deepcopy(self.task.documents[0].fields['_parsing_current']['fields']['borrowers']['machine'])
        revised=visual.RECORDS_PROMPT+' changed request'
        self.fail_page=1
        with patch.object(visual,'RECORDS_PROMPT',revised):
            failed=self.execute();self.apply(failed)
            current=self.task.documents[0].fields['_parsing_current']['fields']['borrowers']['machine']
            self.assertEqual(current['selective_visual'],old['selective_visual'])
            self.assertEqual(current['row_results'],old['row_results'])
            self.assertEqual(current['ai_resolution_basis'],old['ai_resolution_basis'])
            self.assertEqual(current['selective_visual_attempt']['issues'][0]['code'],'VISUAL_SOURCE_RENDER_FAILED')
            self.assertEqual(len(self.sdk),1)
            self.provider.extract_records=Mock(side_effect=ParseError('OTHER_ATTEMPT_DIAGNOSTIC'))
            self.fail_page=None
            again=self.execute();self.apply(again)
            current=self.task.documents[0].fields['_parsing_current']['fields']['borrowers']['machine']
            self.assertEqual(current['selective_visual'],old['selective_visual'])
            self.assertEqual(current['ai_resolution_basis'],old['ai_resolution_basis'])
            self.assertEqual(len(self.sdk),1)

    def test_visual_budget_gap_still_reaches_pending_sdk_and_unchanged_legacy_can_reuse(self):
        self.cfg.max_structure_calls=0
        result=self.execute()
        self.assertEqual(self.wires,[]);self.assertEqual(self.render_calls,[])
        items={item['id']:item for item in self.sdk[0]['items']}
        self.assertEqual(set(items),{'FOL:allowed_currencies','FOL:utilization_currency','FOL:lender_branch',
                                    'FOL:commitment','FOL:interest_period',
                                    'FOL:borrowers','FOL:facility_terms'})
        self.assertEqual({key for key,item in items.items()
                          if 'VISUAL_SOURCE_CALL_BUDGET_EXCEEDED' in item['gaps']},{'FOL:borrowers'})
        task,receipt=self.commitment()
        machine=task.documents[0].fields['_parsing']['fields']['commitment']['machine']
        machine['candidates'][0]['evidence'][0]['method']='vision_image'
        # An unchanged completed legacy answer may be reused; lack of a new
        # visual index is not itself a reason to repeatedly invoke SDK.
        reused=self.execute(task,receipt)
        self.assertEqual(reused['field_resolution']['attempted_ids'],[])
        self.assertEqual(len(self.sdk),1)

    def test_successful_source_attempt_diagnostics_do_not_change_field_basis(self):
        result=self.execute();self.apply(result)
        machine=self.task.documents[0].fields['_parsing_current']['fields']['borrowers']['machine']
        old_basis=deepcopy(machine['ai_resolution_basis'])
        machine['selective_visual']['attempts'].append(dict(status='diagnostic-only',exception_type='Recorded'))
        again=self.execute()
        self.assertEqual(again['field_resolution']['attempted_ids'],[])
        self.assertEqual(len(self.sdk),1);self.assertEqual(len(self.wires),1)
        self.assertEqual(next(f for f in again['documents'][0]['fields'] if f['key']=='borrowers')['ai_resolution_basis'],old_basis)

    def test_wrong_original_binding_prevents_all_external_work(self):
        self.path.write_bytes(b'changed original')
        result=self.execute()
        self.assertEqual(result['documents'],[])
        self.assertEqual(self.render_calls,[]);self.assertEqual(self.sdk,[])
        self.assertEqual(result['field_resolution']['errors'][0]['code'],'SOURCE_BINDING_MISMATCH')

    def test_native_companion_read_uses_registered_ocr_pages_not_old_model_page(self):
        functions=refresh_functions();reads=[]
        def page(number):
            def extract():reads.append(number);return 'controlled native page'
            return SimpleNamespace(extract_text=extract)
        with patch('pdfplumber.open',return_value=nullcontext(SimpleNamespace(pages=[page(n) for n in range(1,5)]))):
            self.functions['_native_source_pages']=functions['_native_source_pages']
            task,receipt=self.commitment()
            self.execute(task,receipt)
        self.assertEqual(reads,[2])

    def test_new_visual_source_is_not_hidden_by_old_accepted_code_mapping(self):
        task,receipt=self.commitment()
        old=task.documents[0].fields['_parsing_current']['fields']['commitment']['machine']
        old.update(method='code_mapping',value_origin='code')
        old.pop('ai_resolution');old.pop('ai_resolution_applied')
        field=next(f for f in receipt['documents'][0]['fields'] if f['key']=='commitment')
        field.clear();field.update(deepcopy(old))
        self.execute(task,receipt)
        self.assertEqual([i['id'] for i in self.sdk[0]['items']],['DRAW:commitment'])


class SelectedRendererTests(unittest.TestCase):
    def test_only_selected_pages_render_one_failure_retains_other_page_and_closes_handles(self):
        calls=[];closed=[]
        image=Image.new('RGB',(20,30),'white')
        class Document:
            def __len__(self):return 45
            def __getitem__(self,index):
                calls.append(index+1)
                if index==4:raise ValueError('controlled page failure')
                return SimpleNamespace(get_size=lambda:(20,30),close=lambda:closed.append('page'),
                    render=lambda **kw:SimpleNamespace(to_pil=lambda:image,close=lambda:closed.append('bitmap')))
        with patch('socket.socket.connect',side_effect=AssertionError('NETWORK')), \
             patch('pypdfium2.PdfDocument',return_value=nullcontext(Document())):
            pages,issues=render_selected_pages(Path('not-read.pdf'),[5,6],ParserSettings(_env_file=None))
        self.assertEqual(calls,[5,6]);self.assertEqual([p.number for p in pages],[6])
        self.assertEqual(issues[0]['page'],5);self.assertEqual(closed,['bitmap','page'])


if __name__=='__main__':unittest.main()
