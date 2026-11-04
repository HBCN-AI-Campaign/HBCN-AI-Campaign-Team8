"""No-network contracts for the small production-provider diagnostic runner."""
import base64
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from scripts import parse_bad_case_pair as runner
from app.parsing.contracts import Page, Block
from app.parsing.providers import OpenAICompatibleVisionProvider


class BadCaseRunnerTests(unittest.TestCase):
    def views(self):
        data=BytesIO();Image.new('RGB',(50,100),'white').save(data,format='PNG')
        return [Page(2,50,100,data.getvalue(),[Block('p2b0','Original source text',[.1,.2,.8,.3],1,'fixture')])]

    def case(self):
        return dict(doc_code='DOC-01',source_sha256='a'*64,type_code='DRAWDOWN_INSTRUCTION',key='interest_rate',
            definition=dict(key='interest_rate',label='Rate',data_type='text',visual=True,required=False,aliases=[],note='Read actual marks'),
            field=dict(value='OLD_ANSWER_SECRET',raw_value='OLD_RAW_SECRET',reason='OLD_REASON_SECRET',
                       suggested_value='OLD_SUGGESTION_SECRET',candidates=[]))

    def cfg(self):
        return runner.ParserSettings(_env_file=None,vision_base_url='https://offline.invalid/v1',
            vision_api_key='SECRET_KEY',vision_model=runner.APPROVED_VISION_MODEL,
            semantic_model=runner.APPROVED_SEMANTIC_MODEL,vision_image_enabled=True)

    def test_prepare_default_never_constructs_http_or_loads_credentials(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner,'prepare',return_value={'prepared':'fixture'}), \
             patch.object(runner,'ParserSettings',side_effect=AssertionError('No credential load in prepare')), \
             patch('httpx.Client',side_effect=AssertionError('No network client in prepare')), \
             patch('socket.socket.connect',side_effect=AssertionError('No network')):
            self.assertEqual(runner.main(['--out',folder]),0)

    def test_visual_request_uses_production_provider_and_safe_recording(self):
        def handler(request):
            body=json.loads(request.content)
            self.assertEqual(body['model'],runner.APPROVED_VISION_MODEL)
            self.assertEqual(body['messages'][0]['content'],runner.SYSTEM_PROMPT)
            data=json.loads(body['messages'][1]['content'][0]['text'])
            self.assertEqual(data['fields'],[self.case()['definition']])
            self.assertNotIn('OLD_',json.dumps(body))
            image=next(x for x in body['messages'][1]['content'] if x['type']=='image_url')
            self.assertEqual(base64.b64decode(image['image_url']['url'].split(',',1)[1]),self.views()[0].image)
            return httpx.Response(200,headers={'x-request-id':'fixture-request'},json=dict(id='fixture-response',
                model=runner.APPROVED_VISION_MODEL,usage=dict(prompt_tokens=100,completion_tokens=10),
                choices=[dict(finish_reason='stop',message=dict(content=json.dumps({'fields':[
                    dict(key='interest_rate',value=None,raw_value='Original source text',block_ids=['p2b0'],page=2,visual_state='ambiguous')]})))]))
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            recorder=runner.RecordedClient(client);provider=OpenAICompatibleVisionProvider(self.cfg(),recorder)
            result=runner.run_layer(provider,recorder,self.case(),self.views(),'vision')
        self.assertEqual(result['status'],'returned')
        self.assertFalse(result['value_nonempty'])
        self.assertEqual(result['usage']['prompt_tokens'],100)
        self.assertEqual(result['requests'][0]['request_id'],'fixture-request')
        self.assertTrue(result['requests'][0]['content_nonempty'])
        self.assertNotIn('SECRET_KEY',json.dumps(result))
        self.assertNotIn('data:image',json.dumps(result))
        self.assertIsNotNone(result['public_price_estimate'])

    def test_semantic_seam_uses_only_selected_readings_and_production_contract(self):
        candidates=[dict(method='vision',value='Uncertain visual reading',visual_state='ambiguous',page=2)]
        expected=dict(id='DOC-01:interest_rate',value='Uncertain visual reading',value_origin='ai',
            verification_status='needs_review',confidence=None,reason='Unreadable marks',reminder='Check source',evidence_refs=[])
        def handler(request):
            body=json.loads(request.content)
            self.assertEqual(body['model'],runner.APPROVED_SEMANTIC_MODEL)
            self.assertEqual(body['messages'][0]['content'],runner.semantic_instructions())
            self.assertNotIn('OLD_',json.dumps(body))
            self.assertFalse(any(p.get('type')=='image_url' for p in body['messages'][1]['content']))
            payload=json.loads(body['messages'][1]['content'][0]['text'])
            self.assertEqual(payload['documents'][0]['fields'][0]['candidates'],candidates)
            self.assertIn('field_evidence_instruction',payload)
            self.assertIn('field_source_context',payload)
            return httpx.Response(200,json={'choices':[dict(finish_reason='stop',message=dict(content=json.dumps({'items':[expected]})))]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            recorder=runner.RecordedClient(client);provider=OpenAICompatibleVisionProvider(self.cfg(),recorder)
            result=runner.run_layer(provider,recorder,self.case(),self.views(),'semantic',candidates)
        self.assertEqual(result['status'],'returned')
        self.assertEqual(result['item']['verification_status'],'needs_review')
        self.assertIsNone(result['public_price_estimate'])

    def test_http_truncation_empty_and_invalid_dto_are_distinct_from_returned_null(self):
        for layer,status,payload in [
            ('vision',503,{}),
            ('vision',200,{'choices':[dict(finish_reason='length',message=dict(content='{}'))]}),
            ('vision',200,{'choices':[dict(finish_reason='stop',message=dict(content=''))]}),
            ('vision',200,{'choices':[dict(finish_reason='stop',message=dict(content='{"fields":[]}'))]}),
            ('semantic',200,{'choices':[dict(finish_reason='stop',message=dict(content='{"items":[]}'))]}),
        ]:
            with self.subTest(layer=layer,status=status,payload=payload):
                with httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(status,json=payload))) as client:
                    recorder=runner.RecordedClient(client);provider=OpenAICompatibleVisionProvider(self.cfg(),recorder)
                    result=runner.run_layer(provider,recorder,self.case(),self.views(),layer,[])
                self.assertEqual(result['status'],'failed')
                self.assertEqual(result['requests'][0]['http_status'],status)

    def test_pair_changes_only_image_scale_and_preserves_same_ocr(self):
        p=self.views()[0];enlarged=runner.upscale_page(p,16000000)[0];enlarged.blocks=deepcopy(p.blocks)
        requests=[]
        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[dict(finish_reason='stop',message=dict(content='{"fields":[]}'))]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            recorder=runner.RecordedClient(client);provider=OpenAICompatibleVisionProvider(self.cfg(),recorder)
            provider.extract([p],self.case()['type_code'],[self.case()['definition']],visual=True)
            provider.extract([enlarged],self.case()['type_code'],[self.case()['definition']],visual=True)
        images=[]
        for request in requests:
            parts=request['messages'][1]['content']
            images.append(parts.pop())
        self.assertNotEqual(images[0],images[1])
        self.assertEqual(requests[0],requests[1])

    def test_cached_input_cost_is_not_double_counted(self):
        # Direct API completion_tokens already includes reasoning. An ancillary
        # reasoning count must not be added a second time by the estimator.
        usage=dict(prompt_tokens=1000,completion_tokens=100,cached_input_tokens=600,reasoning_tokens=30)
        estimate=runner.estimate(usage,runner.APPROVED_VISION_MODEL)
        self.assertAlmostEqual(estimate['estimated_cny'],(400*.8+600*.1+100*2.7)/1000000)
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'result.json';runner.save(p,{'first':True})
            with self.assertRaises(FileExistsError):runner.save(p,{'overwrite':True})

    def test_sdk_uses_explicit_instance_and_real_adapter_seam_without_direct_http(self):
        from app import assistant_business
        candidate=dict(id='DOC-01:interest_rate',value='Uncertain reading',value_origin='ai',verification_status='needs_review',
            confidence=None,reason='Uncertain',reminder='Retained',evidence_refs=[])
        def sdk(operation,payload):
            self.assertEqual(operation,'field_resolution')
            self.assertEqual(assistant_business.settings.ASSISTANT_RUNTIME_URL,'http://127.0.0.1:8091')
            self.assertIsNone(payload['items'][0]['current_value'])
            self.assertNotIn('OLD_',json.dumps(payload))
            return dict(items=[candidate],model_trace=[dict(model=runner.APPROVED_SEMANTIC_MODEL,tokens=dict(input=100,output=10,reasoning=30,cache=dict(read=20)))],error=None)
        before=assistant_business.settings
        try:
            with patch.object(assistant_business,'run_business_analysis',side_effect=sdk), \
                 patch('httpx.Client',side_effect=AssertionError('SDK does not use runner direct client')):
                result=runner.run_sdk_layer(self.case(),[], 'http://127.0.0.1:8091')
            self.assertEqual(result['status'],'returned')
            self.assertEqual(result['actual_models'],[runner.APPROVED_SEMANTIC_MODEL])
            self.assertEqual(result['usage']['prompt_tokens'],120)
            self.assertEqual(result['usage']['visible_output_tokens'],10)
            self.assertEqual(result['usage']['reasoning_tokens'],30)
            self.assertEqual(result['usage']['completion_tokens'],40)
            prices=result['public_price_estimate']['prices']
            self.assertAlmostEqual(result['public_price_estimate']['estimated_cny'],
                (100*prices['input']+20*prices['cached_input']+40*prices['output'])/1_000_000)
            self.assertIn('billing unknown',result['token_usage_basis'])
            self.assertEqual(result['sdk_model_event_count'],1)
        finally:assistant_business.settings=before

    def test_sdk_resume_preserves_old_plan_and_result_without_recalling_vision(self):
        for unsafe_change in (False,True):
            with self.subTest(unsafe_change=unsafe_change), tempfile.TemporaryDirectory() as folder:
                root=Path(folder);image=self.views()[0].image;(root/'input.png').write_bytes(image)
                case=self.case();case['views']={'baseline':[dict(page=2,width=50,height=100,image_file='input.png',blocks=[])]}
                code={'code/backend/scripts/parse_bad_case_pair.py':'0'*64}
                if unsafe_change:code['code/backend/app/parsing/providers.py']='0'*64
                plan=dict(visual_prompt_sha256=runner.sha(runner.SYSTEM_PROMPT.encode()),semantic_prompt_sha256='old-semantic',
                    source_code=code,cases={'rate':case})
                runner.save(root/'plan.private.json',plan);before=(root/'plan.private.json').read_bytes()
                reused=dict(plan_sha256=runner.sha(runner.encoded(plan)),results={'rate':{'baseline':{'vision':
                    dict(status='returned',candidates=[dict(method='vision',value=None)])}}})
                runner.save(root/'vision.private.json',reused);vision_before=(root/'vision.private.json').read_bytes()
                argv=['--out',folder,'--case','rate','--variant','baseline','--layer','semantic','--semantic-transport','sdk',
                    '--runtime-url','http://127.0.0.1:8091','--reuse-vision',str(root/'vision.private.json'),'--resume-sdk','--execute']
                with patch.object(runner,'prepare',return_value=plan),patch.object(runner,'ParserSettings',return_value=self.cfg()), \
                     patch.object(runner,'run_sdk_layer',return_value=dict(status='returned')) as sdk, \
                     patch.object(OpenAICompatibleVisionProvider,'extract',side_effect=AssertionError('No repeat vision')):
                    if unsafe_change:
                        with self.assertRaisesRegex(ValueError,'CODE_CHANGED'):runner.main(argv)
                        sdk.assert_not_called()
                    else:
                        self.assertEqual(runner.main(argv),0);sdk.assert_called_once()
                        report=runner.read(root/'result-semantic-sdk-resume-rate-baseline.private.json')
                        self.assertFalse(report['sdk_resume']['vision_reexecuted'])
                        self.assertEqual(report['sdk_resume']['model_selection'],'runtime default; no override')
                self.assertEqual((root/'plan.private.json').read_bytes(),before)
                self.assertEqual((root/'vision.private.json').read_bytes(),vision_before)

    def test_blank_cache_identity_binds_unique_final_source_without_answers(self):
        case=self.case();case['doc_code']='';original=deepcopy(case)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'receipt.json'
            receipt=dict(documents=[dict(doc_code='FORMAL-01',type_code=case['type_code'],
                source_sha256=case['source_sha256'],fields=[dict(value='FORBIDDEN_FINAL_ANSWER')])])
            runner.save(path,receipt)
            original_read=runner.read
            def read(p):
                if Path(p)==runner.EVIDENCE/'final-parse-metadata.json':return dict(private_receipt=str(path))
                return original_read(p)
            with patch.object(runner,'read',side_effect=read):
                bound=runner.bind_identity(case)
                self.assertEqual(bound['doc_code'],'FORMAL-01')
                self.assertNotIn('FORBIDDEN_FINAL_ANSWER',json.dumps(bound))
                self.assertEqual(case,original)
                receipt['documents'].append(deepcopy(receipt['documents'][0]))
                path.write_text(json.dumps(receipt),encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'IDENTITY_NOT_UNIQUE'):runner.bind_identity(case)


if __name__=='__main__':unittest.main()
