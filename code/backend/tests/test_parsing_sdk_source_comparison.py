"""SDK source-comparison guidance and cache seams; synthetic DTOs, no AI accuracy claim."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from app.parsing import pipeline
from app.parsing.structured import STRUCTURED_FIELDS


def source():
    original=dict(block_id='block-a',page=1,bbox=[.1,.1,.8,.2],
        text='Alpine Manufacturing Limited (ALP)',method='textin_sdk')
    alternate=dict(page=1,bbox=None,text='Alpine Manufacturng Limited (A.LP)',
        method='vision_image',text_origin='model_transcription')
    return dict(parse_run_id='synthetic-only',documents=[dict(doc_code='LOCAL-FOL',
        type_code='FACILITY_LETTER',source_sha256='synthetic-source',pdf_file='not-opened.pdf',
        fields=[dict(key='borrowers',data_type='rows',status='needs_review',value=None,
            effective_value=None,candidates=[],row_results=[
                dict(value=dict(name='Alpine Manufacturng Limited',short_name='A.LP'),
                    cells=dict(name=dict(sources=[deepcopy(alternate)],ocr_sources=[deepcopy(original)]))),
                dict(value=dict(name='Alpine Manufacturing Limited',short_name='ALP'),
                    cells=dict(name=dict(sources=[deepcopy(original)])))],
            selective_visual=dict(status='completed',input_sha256='synthetic-image-basis',
                source_sha256='synthetic-source',focus_pages=[1],images=[],ocr_sources=[deepcopy(original)])),
            dict(key='borrower_allocations',data_type='rows',status='needs_review',value=None,
                effective_value=None,candidates=[],row_results=[dict(value=dict(borrower_name='ALP'),
                    cells=dict(borrower_name=dict(sources=[deepcopy(original)])))])])])


class SdkSourceComparisonTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect','socket.socket.connect_ex','socket.create_connection',
                       'subprocess.Popen','sqlite3.connect'):
            guard=patch(target,side_effect=AssertionError('OFFLINE_ONLY'))
            guard.start();self.addCleanup(guard.stop)
        self.calls=[]

    def run_sdk(self,operation,payload):
        self.assertEqual(operation,'field_resolution');self.calls.append(deepcopy(payload))
        return dict(items=[dict(id=item['id'],value=({'rows':[dict(name='Alpine Manufacturng Limited',
            short_name='A.LP',name_local=None)]} if item['definition']['key']=='borrowers' else None),
            value_origin='ai',verification_status='needs_review' if item['definition']['key']=='borrowers' else 'missing',
            confidence=None,reason='Synthetic unresolved spelling and column association',
            reminder='Check the uncertain letters',evidence_refs=[])
            for item in payload['items']],model_trace=[])

    def test_guidance_arrives_with_complete_conflicting_and_cross_field_sources(self):
        original=source();before=deepcopy(original)
        result=pipeline.resolve_parse_fields(original,self.run_sdk)
        self.assertEqual(result['field_resolution']['errors'],[])
        request=self.calls[0];borrowers=next(i for i in request['items'] if i['definition']['key']=='borrowers')
        shared=pipeline.field_resolution_definitions('FACILITY_LETTER')['borrowers']
        self.assertNotEqual(borrowers['definition']['note'],shared['note'])
        self.assertIn('同doc_code其他字段的原件来源',borrowers['definition']['note'])
        self.assertIn('逐字符',borrowers['definition']['note'])
        sent=request['documents'][0]['fields']
        self.assertEqual(sent[:2],before['documents'][0]['fields'])
        self.assertEqual(original,before)
        self.assertNotIn(pipeline._BORROWERS_SDK_SOURCE_NOTE,repr(STRUCTURED_FIELDS))

    def test_upgraded_sdk_definition_invalidates_only_borrowers_then_reuses(self):
        original=source();shared=deepcopy(STRUCTURED_FIELDS)
        # Simulate the previous SDK definition digest using the unchanged source shape.
        with patch.object(pipeline,'_sdk_field_definition',side_effect=deepcopy):
            old=pipeline.resolve_parse_fields(original,self.run_sdk)
        old_fields={f['key']:deepcopy(f) for f in old['documents'][0]['fields']}
        self.calls.clear()
        new=pipeline.resolve_parse_fields(old,self.run_sdk)
        self.assertEqual([[i['id'] for i in c['items']] for c in self.calls],[['LOCAL-FOL:borrowers']])
        new_fields={f['key']:f for f in new['documents'][0]['fields']}
        old_basis=old_fields['borrowers']['ai_resolution_basis'];new_basis=new_fields['borrowers']['ai_resolution_basis']
        self.assertNotEqual(old_basis['definition_sha256'],new_basis['definition_sha256'])
        self.assertEqual(old_basis['input_sha256'],new_basis['input_sha256'])
        for key in new_fields.keys()-{'borrowers'}:
            self.assertEqual(old_fields[key]['ai_resolution_basis'],new_fields[key]['ai_resolution_basis'])
        self.assertEqual(new_fields['borrowers']['selective_visual'],old_fields['borrowers']['selective_visual'])
        self.assertEqual(shared,STRUCTURED_FIELDS)
        self.calls.clear();again=pipeline.resolve_parse_fields(new,self.run_sdk)
        self.assertEqual(self.calls,[])
        self.assertEqual(again['field_resolution']['errors'],[])

    def test_instruction_change_invalidates_success_without_changing_pixel_basis(self):
        original=source();first=pipeline.resolve_parse_fields(original,self.run_sdk)
        self.calls.clear()
        with patch.object(pipeline,'_BORROWERS_SDK_SOURCE_NOTE',pipeline._BORROWERS_SDK_SOURCE_NOTE+'再次核对来源。'):
            changed=pipeline.resolve_parse_fields(first,self.run_sdk)
        self.assertEqual([i['id'] for i in self.calls[0]['items']],['LOCAL-FOL:borrowers'])
        before=next(f for f in first['documents'][0]['fields'] if f['key']=='borrowers')
        after=next(f for f in changed['documents'][0]['fields'] if f['key']=='borrowers')
        self.assertEqual(before['selective_visual'],after['selective_visual'])
        self.assertEqual(before['row_results'],after['row_results'])

    def test_model_working_value_is_not_silently_repaired_or_promoted(self):
        result=pipeline.resolve_parse_fields(source(),self.run_sdk)
        field=next(f for f in result['documents'][0]['fields'] if f['key']=='borrowers')
        self.assertEqual(field['value'],[dict(name='Alpine Manufacturng Limited',short_name='A.LP',name_local=None)])
        self.assertEqual(field['verification_status'],'needs_review')
        self.assertEqual(field['value_origin'],'ai')
        self.assertEqual(field['reason'],'Synthetic unresolved spelling and column association')
        self.assertEqual(field['reminder'],'Check the uncertain letters')
        self.assertEqual(field['row_results'],source()['documents'][0]['fields'][0]['row_results'])
        self.assertEqual(field['evidence_refs'],[])

    def test_other_sdk_definitions_and_input_object_are_unchanged(self):
        definitions=pipeline.field_resolution_definitions('FACILITY_LETTER');before=deepcopy(definitions)
        for key,definition in definitions.items():
            sdk=pipeline._sdk_field_definition(definition)
            if key!='borrowers':self.assertEqual(sdk,definition)
            self.assertIsNot(sdk,definition)
        self.assertEqual(definitions,before)


if __name__=='__main__':unittest.main()
