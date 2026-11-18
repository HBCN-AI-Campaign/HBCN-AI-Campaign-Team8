"""Offline HTTP-adapter checks; receipt reads are isolated, no OCR/model calls."""
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.database import get_db
from app.models import Role
from app.parsing.facility import attach_facility_context, task_facility_request
from app.routers.parsing import router
from app.security import get_current_user
from tests.test_parsing_facility import documents, at, as_verified


class FacilityCaseInputTransportTests(unittest.TestCase):
    def setUp(self):
        self.docs=documents()
        at(self.docs,'DD-01','borrower').update(value=None,status='missing')
        self.task=SimpleNamespace(borrower='display only',customer_name_zh='甲公司',customer_name_en='Alpha Ltd.',
            drawdown_currency='USD',drawdown_amount=Decimal('1000.00'))
        app=FastAPI();app.include_router(router)
        app.dependency_overrides[get_current_user]=lambda: SimpleNamespace(id=7,role=Role.OPERATOR,is_active=True)
        app.dependency_overrides[get_db]=lambda: SimpleNamespace(get=lambda model,run_id: SimpleNamespace(task=self.task))
        self.client=TestClient(app)
        self.addCleanup(self.client.close)

    def test_facility_endpoint_transports_both_case_names_without_document_name(self):
        verified={d.doc_code:d.fields for d in as_verified(self.docs)}
        def receipt(doc,owner_id):
            self.assertEqual(owner_id,7)
            return deepcopy(verified[doc.doc_code]),{}
        payload={**task_facility_request(self.task),'documents':[
            dict(doc_code=d['doc_code'],type_code=d['type_code'],fields={},pdf_file='uploads/synthetic.pdf')
            for d in self.docs]}
        with patch('app.parsing.jobs.verified_document',side_effect=receipt):
            response=self.client.post('/api/parsing/facility-context',json=payload)
        self.assertEqual(response.status_code,200,response.text)
        context=response.json()
        self.assertEqual(context['status'],'ready')
        self.assertEqual(context['case_borrower_input']['values'],
                         {'customer_name_zh':'甲公司','customer_name_en':'Alpha Ltd.'})
        self.assertIsNone(context['request']['borrower']['value'])

    def test_read_run_uses_current_task_identity_instead_of_document_prefill(self):
        original={'result':{'documents':deepcopy(self.docs)}}
        with patch('app.parsing.jobs.read_run',return_value=deepcopy(original)):
            response=self.client.get('/api/parsing/runs/'+'a'*32)
        self.assertEqual(response.status_code,200,response.text)
        context=response.json()['result']['facility_context']
        self.assertEqual(context['status'],'ready')
        self.assertEqual(context['case_borrower_input']['source'],'operator_case_input')
        self.assertIsNone(context['request']['borrower']['value'])

    def test_creation_context_is_serializable_and_preserves_independent_sources(self):
        import json
        verified=as_verified(self.docs)
        attach_facility_context(verified,None,7,task_facility_request(self.task))
        saved=json.loads(json.dumps(verified[0].fields['_parsing']['facility_context']))
        self.assertEqual(saved['status'],'ready')
        self.assertEqual(saved['task_request']['drawdown_amount'],'1000.00')
        self.assertEqual(saved['case_borrower_input']['values']['customer_name_en'],'Alpha Ltd.')
        self.assertIsNone(saved['request']['borrower']['value'])
        self.assertIsNone(verified[1].fields['borrower'])


if __name__=='__main__':unittest.main()
