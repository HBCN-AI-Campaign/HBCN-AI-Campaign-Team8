"""Rule import multiplicity and source-only SDK request contracts, no network."""
from copy import deepcopy
import unittest

from app.rule_management.rule_sets import team9_definitions
from app.parsing.pipeline import resolve_parse_fields
from app.parsing.contracts import validate_field_resolution


class ImportedRuleSDKContractTests(unittest.TestCase):
    def personal(self):
        return next(s['definition'] for s in team9_definitions() if s['id']=='guarantee_personal')

    def test_multiple_guarantors_are_list_values_and_scalar_fields_stay_scalar(self):
        definition=self.personal()
        guarantee=next(t for t in definition['document_types'] if t['code']=='PG_GUARANTEE')
        people=next(f for f in guarantee['fields'] if f['key']=='pg_field_5')
        self.assertEqual(people['data_type'],'list')
        self.assertEqual(people['source_definition']['valueMultiplicity'],'entities')
        resolved=validate_field_resolution({'value':['甲','乙'],'value_origin':'ai','verification_status':'needs_review',
            'confidence':None,'evidence_refs':[],'reason':'两位保证人分别列示','reminder':[]},people,'PG1')
        self.assertEqual(resolved['value'],['甲','乙'])
        amounts=[f for t in definition['document_types'] for f in t['fields'] if f['source_definition']['type']=='amount']
        self.assertTrue(amounts)
        self.assertTrue(all(f['data_type']=='money' for f in amounts))

    def test_imported_multi_person_definition_and_raw_values_reach_sdk(self):
        definition=self.personal()
        people=next(f for t in definition['document_types'] if t['code']=='PG_GUARANTEE' for f in t['fields'] if f['key']=='pg_field_5')
        # Preserve the actual imported field unchanged; isolate one key, not semantics.
        scoped={'document_types':[{'code':'PG_GUARANTEE','label':'保证书','fields':[people]}]}
        incoming={'documents':[{'doc_code':'PG1','type_code':'PG_GUARANTEE','source_sha256':'a'*64,
            'review_definition':scoped,'fields':[{'key':'pg_field_5','data_type':'list','value':['甲','乙'],
                'status':'needs_review','issues':[],'candidates':[]}]}]}
        calls=[]
        def answer(operation,payload):
            calls.append(deepcopy(payload))
            return {'items':[{'id':'PG1:pg_field_5','value':['甲','乙'],'value_origin':'ai',
                'verification_status':'needs_review','confidence':None,'evidence_refs':[],
                'reason':'保留两位原文保证人，未代人确认','reminder':[]}]}
        result=resolve_parse_fields(incoming,answer,allow_visual=False)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['items'][0]['definition']['data_type'],'list')
        self.assertIn('全部独立实体',calls[0]['items'][0]['definition']['note'])
        self.assertEqual(calls[0]['documents'][0]['fields'][0]['value'],['甲','乙'])
        field=result['documents'][0]['fields'][0]
        self.assertEqual(field['value'],['甲','乙'])
        self.assertNotEqual(field.get('value_origin'),'human')


if __name__=='__main__':unittest.main()
