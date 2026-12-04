"""Frozen system date and ordinary-rule extension contracts; no external calls."""
from copy import deepcopy
from datetime import datetime as RealDateTime, timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from app.rule_management.catalog import digest
from app.rule_management.system_fields import freeze_system_context
from app.rule_management.rule_sets import team9_definitions
from app.rule_engine.runner import run_all
from app.business_review.service import _finding, _has_complete_source_location
from app.business_review.c1 import C1Client
from app.business_review.c1_workflow import run_c1
from app.business_review.execution import _same_snapshot
from app.business_review.rule_settings import snapshot_receipt
from app.business_review.incremental import basis


def document():
    return NS(id=1,doc_code='G1',type_code='CGT_GUARANTEE',pdf_file=None,
              fields={'cgt_field_6':'2026-12-02','review_business_date':'1900-01-01'},
              field_sources={},field_verifications=[])


def snapshot(disbursement=False):
    selected=next(s for s in team9_definitions() if s['id']=='guarantee_corporate')
    rule=deepcopy(next(r for r in selected['definition']['rules'] if r['rule_id']=='cgt_field_6_not_future'))
    rid='custom_date_rule' if disbursement else rule['rule_id']
    rule.update(rule_id=rid,rule_set_id='disbursement' if disbursement else selected['id'])
    rule['source_rule'].pop('objectScope',None)
    rule['source_rule']['id']=rid
    # Deliberately retain the old export's wrong OCR dependency for compatibility.
    rule['dependencies'].append({'document_type':'CGT_GUARANTEE','field_key':'review_business_date'})
    row={**rule,'version':1,'content_hash':digest(rule),'audit':{}}
    return {'format':'rule-settings-snapshot/1','rule_set_id':rule['rule_set_id'],
        'definition':selected['definition'],'definition_hash':digest(selected['definition']),
        'rules':{rid:row},'snapshot_hash':digest({rid:[1,row['content_hash']]}),'deleted_rules':{},
        'system_context':{'review_business_date':'2026-12-02'}}


def task(doc):
    return NS(id=1,task_code='OFFLINE',documents=[doc],borrower='A',drawdown_currency='',drawdown_amount=None,
              association_data={'_review_config':{'rule_set_id':'guarantee_corporate'}})


class ReviewSystemContextTests(unittest.TestCase):
    def test_acceptance_uses_shanghai_date_and_retries_never_read_clock(self):
        with patch('app.rule_management.system_fields.datetime') as clock:
            clock.now.side_effect=lambda tz: RealDateTime(2026,12,1,17,0,tzinfo=timezone.utc).astimezone(tz)
            context=freeze_system_context()
            self.assertEqual(context,{'review_business_date':'2026-12-02'})
        with patch('app.rule_management.system_fields.datetime') as clock:
            clock.now.side_effect=AssertionError('Retry must not read the clock')
            self.assertEqual(freeze_system_context(context),context)
            self.assertEqual(freeze_system_context({}),{})

    def test_new_export_keeps_date_source_but_excludes_ocr_field(self):
        for selected in team9_definitions():
            definition=selected['definition']
            self.assertFalse(any(f['key']=='review_business_date' for t in definition['document_types'] for f in t['fields']))
            self.assertTrue(any(f['id']=='review_business_date' for f in definition['source_manifest']['fields']))
            self.assertTrue(any(f['key']=='review_business_date' for f in definition['system_fields']))

    def test_frozen_date_overrides_old_ocr_value_and_no_date_remains_unknown(self):
        doc=document();snap=snapshot()
        result=run_all([doc],rule_snapshot=snap)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].status.value,'pass')
        self.assertFalse(any(len(r)>3 and r[3].get('field_key')=='review_business_date' for r in result[0].detail))
        snap.pop('system_context')
        self.assertEqual(run_all([doc],rule_snapshot=snap)[0].status.value,'warn')

    def test_date_reaches_c1_and_custom_disbursement_rule_executes_once(self):
        doc=document();snap=snapshot(disbursement=True);case=task(doc)
        case.association_data={'_review_config':{'rule_set_id':'disbursement'}}
        results=run_all([doc],rule_snapshot=snap)
        self.assertEqual([r.rule_id for r in results],['custom_date_rule'])
        self.assertEqual(results[0].status.value,'pass')
        seen=[]
        def answer(operation,payload,*,model):
            seen.append(deepcopy(payload))
            return {'items':[{'id':i['id'],'status':'needs_review','review_issue':'missing_evidence',
                'reason':'Offline request interception','reminder':[],'evidence_refs':[]} for i in payload['items']]}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED',True), \
             patch('app.business_review.c1.run_business_analysis',side_effect=answer), \
             patch('app.business_review.c1_workflow.C1Client',return_value=C1Client()):
            run_c1(case,[_finding(r) for r in results],_has_complete_source_location,rule_snapshot=snap)
        self.assertEqual(sum(len(p['items']) for p in seen),1)
        self.assertTrue(all(p['system_context']==snap['system_context'] for p in seen))
        self.assertTrue(all('OCR' in p['system_context_source'] for p in seen))
        self.assertFalse(any(d['field_key']=='review_business_date' for p in seen for i in p['items']
                             for d in (i['rule_result'].get('rule_settings') or {}).get('dependencies',[])))

    def test_receipt_and_reuse_bind_frozen_context_but_keep_old_snapshots(self):
        snap=snapshot();doc=document();case=task(doc);finding=_finding(run_all([doc],rule_snapshot=snap)[0])
        receipt=snapshot_receipt(snap)
        self.assertEqual(receipt['system_context'],snap['system_context'])
        first=basis(case,finding,'fixed',{},rule_snapshot=snap)
        changed=deepcopy(snap);changed['system_context']['review_business_date']='2026-12-03'
        self.assertNotEqual(first['hash'],basis(case,finding,'fixed',{},rule_snapshot=changed)['hash'])
        self.assertFalse(_same_snapshot(snap,changed))
        old=deepcopy(snap);old.pop('system_context')
        self.assertFalse(_same_snapshot(snap,old))
        self.assertTrue(_same_snapshot(snap,old,compare_context=False))
        self.assertTrue(_same_snapshot(old,snap))


if __name__=='__main__':unittest.main()
