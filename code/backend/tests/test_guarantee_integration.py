"""Offline end-to-end seams for dynamic configuration, subjects and C1 inputs."""
import ast
import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.parsing.registry import FIELDS, TYPE_LABELS
from app.parsing.review_registry import use_definition, definition_version
from app.parsing.pipeline import ParsingPipeline, resolve_parse_fields
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.business_review.subject_groups import save_subjects, subject_view
from app.business_review.review_configuration import read_config, snapshot_for_task
from app.business_review.service import input_fingerprint, _finding, _has_complete_source_location
from app.business_review.c1 import C1Client
from app.business_review.c1_workflow import run_c1
from app.rule_engine.runner import run_all
from app.rule_management.catalog import digest
from app.rule_management.rule_sets import team9_definitions


def doc(identity,kind,fields):
    return SimpleNamespace(id=identity,doc_code=f'DOC-{identity}',type_code=kind,fields=fields,
        field_sources={},field_verifications=[],pdf_file=None)


def task(documents,definition=None):
    return SimpleNamespace(id=1,task_code='OFFLINE-GUARANTEE',borrower='Test borrower',drawdown_currency='',
        drawdown_amount=None,documents=documents,association_data={'_review_config':{
            'rule_set_id':'guarantee_personal','definition':definition or {},'privacy_enabled':False}})


def snapshot(kind='corporate'):
    selected=next(s for s in team9_definitions() if s['id']==f'guarantee_{kind}')
    rules={}
    for source in selected['definition']['rules']:
        row={**copy.deepcopy(source),'rule_set_id':selected['id']}
        rules[row['rule_id']]={**row,'version':1,'content_hash':digest(row),'audit':{}}
    return {'format':'rule-settings-snapshot/1','rule_set_id':selected['id'],'rules':rules,'deleted_rules':{},
        'definition':selected['definition'],'definition_hash':digest(selected['definition']),
        'snapshot_hash':digest({k:[v['version'],v['content_hash']] for k,v in sorted(rules.items())}),
        'review_model':'deepseek-v4.1-flash'}


class GuaranteeIntegrationTests(unittest.TestCase):
    def test_two_simultaneous_definitions_do_not_change_global_registry(self):
        original=copy.deepcopy(FIELDS.get('DRAWDOWN_INSTRUCTION'))
        barrier=Barrier(2)
        def inspect(mark):
            definition={'document_types':[{'code':'SHARED_TEST_TYPE','label':mark,
                'fields':[{'key':mark,'label':mark,'data_type':'text','required':False}]}]}
            with use_definition(definition):
                barrier.wait(timeout=10)
                return TYPE_LABELS['SHARED_TEST_TYPE'],FIELDS['SHARED_TEST_TYPE'][0]['key'],definition_version(definition)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(inspect,'corporate');second=pool.submit(inspect,'personal')
            a,b=first.result(),second.result()
        self.assertEqual(a[:2],('corporate','corporate'))
        self.assertEqual(b[:2],('personal','personal'))
        self.assertNotEqual(a[2],b[2])
        self.assertNotIn('SHARED_TEST_TYPE',FIELDS)
        self.assertEqual(FIELDS['DRAWDOWN_INSTRUCTION'],original)

    def test_dynamic_pipeline_calls_semantics_with_selected_fields(self):
        definition={'document_types':[{'code':'PG_NOTE','label':'本票',
            'fields':[{'key':'custom_guarantor','label':'保证人','data_type':'text','required':True,
                       'note':'完整保留本件保证人','aliases':['保证人']}]}]}
        observed=[]
        class Semantic:
            def extract(self,pages,type_code,specs,visual):
                observed.append((type_code,copy.deepcopy(specs),visual))
                return []
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'source.pdf';path.write_bytes(b'%PDF-offline')
            page=Page(1,100,100,b'',blocks=[Block('p1b1','甲保证人',[.1,.1,.4,.2],1,'native')],needs_ocr=False)
            pipeline=ParsingPipeline(cfg=ParserSettings(result_cache_enabled=False,result_cache_dir=folder),
                ocr=object(),semantic=Semantic(),review_definition=definition)
            with patch('app.parsing.pipeline.prepare',return_value=[page]):
                result=pipeline.parse_document(path,'note.pdf',type_code='PG_NOTE')
        self.assertEqual(result['type_code'],'PG_NOTE')
        self.assertEqual([f['key'] for f in result['fields']],['custom_guarantor'])
        self.assertEqual(len(observed),2)
        self.assertEqual({v[2] for v in observed},{True,False})
        self.assertTrue(all(v[1][0]['note']=='完整保留本件保证人' for v in observed))

    def test_dynamic_fields_enter_sdk_for_each_document_without_foreign_keys(self):
        definition={'document_types':[{'code':'PG_NOTE','label':'本票','fields':[
            {'key':'custom_guarantor','label':'保证人','data_type':'text','required':False,
             'note':'按本票原件读取所有保证人，保持分别列示','source_definition':{'valueMultiplicity':'entities'}}]}]}
        data={'documents':[{'doc_code':f'DOC-{i}','type_code':'PG_NOTE','source_sha256':str(i)*64,
            'review_definition':copy.deepcopy(definition),'fields':[{'key':'custom_guarantor','value':None,
                'status':'needs_review','issues':[]}]} for i in (1,2)]}
        captured=[]
        def run(operation,payload):
            captured.append(copy.deepcopy(payload));return {'items':[]}
        resolved=resolve_parse_fields(data,runner=run,allow_visual=False)
        self.assertEqual(len(captured),2)
        self.assertEqual({p['source_scope']['doc_code'] for p in captured},{'DOC-1','DOC-2'})
        self.assertTrue(all([i['definition']['key'] for i in p['items']]==['custom_guarantor'] for p in captured))
        self.assertTrue(all(p['items'][0]['definition']['source_definition']['valueMultiplicity']=='entities' for p in captured))
        self.assertEqual(len(resolved['documents']),2)

    def test_two_subjects_three_documents_do_not_borrow_other_note(self):
        documents=[doc(1,'PG_GUARANTEE',{'pg_field_5':['甲','乙']}),
            doc(2,'PG_NOTE',{'pg_field_19':'甲','pg_field_17':'100'}),
            doc(3,'PG_NOTE',{'pg_field_19':'乙','pg_field_17':'200'})]
        case=task(documents)
        view=save_subjects(case,{'subjects':[{'id':'a','name':'甲','role':'personal_guarantee','document_ids':[2]},
            {'id':'b','name':'乙','role':'personal_guarantee','document_ids':[3]}],'shared_document_ids':[1]},1)
        snap=snapshot('personal');snap['subjects']=view
        results=run_all(documents,rule_snapshot=snap)
        self.assertEqual({tuple(r.document_ids) for r in results},{(1,2),(1,3)})
        self.assertEqual(len(results),190)
        self.assertEqual({r.subject_id for r in results},{'a','b'})
        self.assertEqual(subject_view(case)['shared_document_ids'],[1])

    def test_all_corporate_rules_reach_c1_with_source_and_subject_scope(self):
        snap=snapshot('corporate')
        documents=[doc(1,'CGT_GUARANTEE',{'cgt_field_9':'甲公司'}),doc(2,'CGT_FACILITY',{'cgt_facility_guarantor':'甲公司'}),
                   doc(3,'CGT_GUARANTEE',{'cgt_field_9':'乙公司'})]
        case=task(documents,snap['definition'])
        case.association_data['_review_config']['rule_set_id']='guarantee_corporate'
        scope={'subjects':[{'id':'a','name':'甲公司','role':'corporate_guarantee','document_ids':[1]}],'shared_document_ids':[2]}
        snap['subjects']=scope
        findings=[_finding(row) for row in run_all(documents,rule_snapshot=snap)]
        captured=[]
        def run(operation,payload,*,model):
            captured.append(copy.deepcopy(payload))
            return {'items':[{'id':item['id'],'status':'needs_review','review_issue':'missing_evidence',
                'reason':'隔离测试保留未决，不伪造业务通过','reminder':[],'evidence_refs':[]}
                for item in payload['items']]}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED',True), \
             patch('app.business_review.c1.run_business_analysis',side_effect=run), \
             patch('app.business_review.c1_workflow.C1Client',return_value=C1Client()):
            run_c1(case,findings,_has_complete_source_location,rule_snapshot=snap)
        items=[i for p in captured for i in p['items']]
        self.assertEqual(len(items),150)
        self.assertEqual({i['id'] for i in items},{f['finding_id'] for f in findings})
        self.assertTrue(all(p['rule_set_id']=='guarantee_corporate' for p in captured))
        self.assertTrue(all(p['transaction_scope']['kind']=='guarantee_subject' for p in captured))
        self.assertTrue(all(set(p['transaction_scope']['document_ids'])=={1,2} for p in captured))
        self.assertTrue(all({d['doc_id'] for d in p['authorized_evidence']['documents']}=={1,2} for p in captured))
        self.assertFalse(any('fol_special_terms_scope' in p for p in captured))
        bank=next(i for i in items if i['rule_result']['business_rule_id']=='cgt_bank_4')
        self.assertIn('cgt_facility_lender',bank['definition'])
        self.assertTrue(bank['rule_result']['source_definition_original']['comparison']['counterpartFields'])
        self.assertFalse(any(i['rule_result']['business_rule_id'].startswith('R01') for i in items))

    def test_unconfigured_legacy_case_keeps_exact_baseline_fingerprint(self):
        import app.business_review.service as service
        source=subprocess.check_output(['git','show','a818ded6d9ca753707333c66d11ed6fa62bcf1c4:code/backend/app/business_review/service.py'],
            cwd=Path(__file__).parents[3],text=True,encoding='utf-8')
        tree=ast.parse(source)
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='input_fingerprint')
        code=compile(ast.Module(body=[node],type_ignores=[]),'<baseline-fingerprint>','exec')
        namespace=dict(service.__dict__);exec(code,namespace)
        case=task([doc(1,'PAYMENT_INSTRUCTION',{'amount':'123.40','currency':'USD'})])
        case.association_data={}
        self.assertEqual(input_fingerprint(case),namespace['input_fingerprint'](case))
        case.association_data={'_review_config':{'rule_set_id':'disbursement','assistant_fill_enabled':True,'privacy_enabled':False}}
        self.assertEqual(input_fingerprint(case),namespace['input_fingerprint'](case))


if __name__=='__main__':unittest.main()
