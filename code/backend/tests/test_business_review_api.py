import contextlib
import io
import unittest
import hashlib
import json
from pathlib import Path
import tempfile
import uuid
import subprocess
import sys
import sqlite3
import os
from unittest.mock import patch
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import Base, get_db
from app.main import app
from app.security import create_access_token
from app.business_review.storage import BusinessReviewAudit, BusinessReviewRun
from app.business_review.graph import run_review as run_graph
from app.business_review.decision import ModelJudgment


class BusinessReviewAPITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="business-review-api-")
        self.root=Path(self.temp.name)
        self.receipts=self.root/"runs";self.receipts.mkdir()
        self.uploads=self.root/"uploads";self.uploads.mkdir()
        self.patches=[patch("app.parsing.jobs.DATA_DIR",self.receipts),patch("app.config.UPLOAD_DIR",self.uploads)]
        for p in self.patches:p.start()
        self.engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions=sessionmaker(bind=self.engine,expire_on_commit=False)
        with self.sessions() as db:
            for name,role in [("review",models.Role.REVIEWER),("owner",models.Role.OPERATOR),("other",models.Role.OPERATOR)]:
                db.add(models.User(username=name,display_name=name,hashed_password="unused",role=role))
            db.commit()
            owner=db.query(models.User).filter_by(username="owner").one()
            task=models.ReviewTask(task_code="REVIEW-TEST",borrower="ABCD",drawdown_currency="CNY",drawdown_amount=12000000,submitted_by=owner.id)
            for code,kind,fields in [("D1","DRAWDOWN_INSTRUCTION",{"amount":"12000000.00","currency":"CNY"}),
                                     ("PI1","PAYMENT_INSTRUCTION",{"amount":"440593.46","currency":"CNY"})]:
                # Immutable server receipt + exact file bytes, not HTTP quality claims.
                pdf=self.uploads/f"{code}.pdf";self.write_scope_pdf(pdf)
                run_id=uuid.uuid4().hex
                original=dict(doc_code=code,type_code=kind,pdf_file=f"uploads/{code}.pdf",
                    source_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
                    fields=[dict(key=key,value=value,status="accepted",confidence=.99,
                                 source={"page":1,"quote":str(value)}) for key,value in fields.items()])
                (self.receipts/(run_id+".json")).write_text(json.dumps(dict(id=run_id,owner_id=owner.id,state="completed",
                    result={"documents":[original]})),encoding="utf-8")
                task.documents.append(models.Document(doc_code=code,type_code=kind,fields={**fields,"_parsing":{"run_id":run_id}},
                                                       pdf_file=f"uploads/{code}.pdf",field_sources={}))
            db.add(task);db.commit()
        def db_override():
            with self.sessions() as db:yield db
        app.dependency_overrides[get_db]=db_override
        self.client=TestClient(app)
        self.headers={name:{"Authorization":"Bearer "+create_access_token(name,role)} for name,role in [("review","reviewer"),("owner","operator"),("other","operator")]}
        self.base="/api/tasks/REVIEW-TEST"

    def tearDown(self):
        app.dependency_overrides.clear();self.client.close();self.engine.dispose()
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()

    def start(self):
        r=self.client.post(self.base+"/business-review/run",headers=self.headers["review"])
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def test_whole_goods_review_keeps_machine_receipts_and_invalidates_old_report(self):
        from tests.test_business_review_trade_goods import GoodsQuantityTests
        from tests.test_business_review_goods_review import payload,quantity
        example=GoodsQuantityTests().snapshot()
        self.install_payee_receipts(documents=[d for d in example.documents if d.doc_code in {'CT1','IV1'}],review_scope=False)
        receipts={p.name:p.read_bytes() for p in self.receipts.glob('*.json')}
        before=self.start();self.assertEqual(next(f['status'] for f in before['report']['findings'] if f['id']=='T09'),'pending')
        for code,rows in [('CT1',[quantity('Steel A','40'),quantity('Steel B','60')]),('IV1',[quantity('Steel A','50'),quantity('Steel B','50')])]:
            context=self.client.get(self.base+'/business-review/goods',headers=self.headers['review']).json()
            response=self.client.post(self.base+'/business-review/goods',headers=self.headers['review'],json=payload(context,code,rows))
            self.assertEqual(response.status_code,200,response.text)
            self.assertTrue(response.json()['requires_rerun'])
            self.assertEqual(self.client.post(self.base+'/business-review/goods',headers=self.headers['review'],json=payload(context,code,rows)).status_code,409)
        self.assertTrue(self.client.get(self.base+'/business-review',headers=self.headers['review']).json()['stale'])
        after=self.start();fs={f['id']:f for f in after['report']['findings']}
        self.assertEqual([fs[k]['status'] for k in ('T09','T09:item:0','T09:item:1')],['fail','fail','pass'])
        self.assertTrue(any(e['verification']=='reviewer' for e in fs['T09:item:0']['evidence']))
        self.assertEqual(fs['T10']['status'],'pending')
        self.assertEqual({p.name:p.read_bytes() for p in self.receipts.glob('*.json')},receipts)
        loaded=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertFalse(loaded['stale']);self.assertEqual(loaded['report'],after['report'])
        audits=self.client.get(self.base+'/business-review/audit',headers=self.headers['review']).json()
        reviews=[a for a in audits if a['kind']=='goods_review']
        self.assertEqual(len(reviews),2);self.assertTrue(all(a['data']['before'] is None for a in reviews))
        self.assertEqual(self.client.post(self.base+'/complete',headers=self.headers['review'],json={'comment':'synthetic pending'}).status_code,409)

    def test_goods_review_rejects_roles_invalid_cells_and_stale_document_binding_atomically(self):
        from tests.test_business_review_trade_goods import GoodsQuantityTests
        from tests.test_business_review_goods_review import payload,quantity
        from copy import deepcopy
        self.install_payee_receipts(documents=[d for d in GoodsQuantityTests().snapshot().documents if d.doc_code=='CT1'],review_scope=False)
        endpoint=self.base+'/business-review/goods'
        context=self.client.get(endpoint,headers=self.headers['review']).json();valid=payload(context,'CT1',[quantity()])
        for user in ('owner','other'):
            self.assertEqual(self.client.get(endpoint,headers=self.headers[user]).status_code,403)
            self.assertEqual(self.client.post(endpoint,headers=self.headers[user],json=valid).status_code,403)
        for change in ('hash','page_count','page','missing','incomplete','count','extra'):
            with self.subTest(change=change):
                p=deepcopy(valid)
                if change=='hash':p['file_sha256']='f'*64
                elif change=='page_count':p['page_count']=2
                elif change=='page':p['rows'][0]['cells']['quantity'][0]['page']=2
                elif change=='missing':p['rows'][0]['cells'].pop('quantity')
                elif change=='incomplete':p['all_pages_checked']=False
                elif change=='count':p['expected_rows']=2
                elif change=='extra':p['verification']='reviewer'
                response=self.client.post(endpoint,headers=self.headers['review'],json=p)
                self.assertEqual(response.status_code,422,response.text)
                self.assertEqual(self.client.get(endpoint,headers=self.headers['review']).json()['input_digest'],context['input_digest'])
        with self.sessions() as db:
            self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind='goods_review').count(),0)
            for status in (models.TaskStatus.AI_REVIEWING,models.TaskStatus.COMPLETED):
                task=db.query(models.ReviewTask).one();task.status=status;db.commit()
                self.assertEqual(self.client.post(endpoint,headers=self.headers['review'],json=valid).status_code,409)

    def test_goods_review_is_not_reused_after_original_bytes_are_replaced(self):
        from tests.test_business_review_trade_goods import GoodsQuantityTests
        from tests.test_business_review_goods_review import payload,quantity
        self.install_payee_receipts(documents=[d for d in GoodsQuantityTests().snapshot().documents if d.doc_code in {'CT1','IV1'}],review_scope=False)
        endpoint=self.base+'/business-review/goods'
        for code in ('CT1','IV1'):
            context=self.client.get(endpoint,headers=self.headers['review']).json()
            response=self.client.post(endpoint,headers=self.headers['review'],json=payload(context,code,[quantity()]))
            self.assertEqual(response.status_code,200,response.text)
        result=self.start();self.assertEqual(next(f['status'] for f in result['report']['findings'] if f['id']=='T09'),'pass')
        original=self.uploads/'CT1.pdf';original.write_bytes(original.read_bytes()+b'\n%synthetic replacement bytes\n')
        changed=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertTrue(changed['stale'])
        next_result=self.start()
        self.assertEqual(next(f['status'] for f in next_result['report']['findings'] if f['id']=='T09'),'pending')

    def test_goods_and_scalar_corrections_share_the_running_task_lock(self):
        from tests.test_business_review_trade_goods import GoodsQuantityTests
        from tests.test_business_review_goods_review import payload,quantity
        self.install_payee_receipts(documents=[d for d in GoodsQuantityTests().snapshot().documents if d.doc_code=='CT1'],review_scope=False)
        context=self.client.get(self.base+'/business-review/goods',headers=self.headers['review']).json()
        table=payload(context,'CT1',[quantity()]);before=self.start();statuses=[]
        async def execute(snapshot,**kwargs):
            other=TestClient(app)
            try:
                statuses.append(other.post(self.base+'/business-review/goods',headers=self.headers['review'],json=table).status_code)
                statuses.append(other.post(self.base+'/business-review/correct',headers=self.headers['review'],json={
                    'input_digest':context['input_digest'],'doc_code':'D1','field':'amount','value':'12000000',
                    'page':1,'quote':'12000000','reason':'合成用例运行中尝试更正，须明确拒绝并保留原件'}).status_code)
            finally:other.close()
            return await run_graph(snapshot,**kwargs)
        with patch('app.routers.business_review.run_review',side_effect=execute):
            response=self.client.post(self.base+'/business-review/retry',headers=self.headers['review'],json=self.retry_payload(before))
        self.assertEqual(response.status_code,200,response.text);self.assertEqual(statuses,[409,409])

    def test_goods_rows_use_current_owned_receipts_and_survive_report_reload(self):
        from copy import deepcopy
        from tests.test_business_review_trade_goods import GoodsQuantityTests, receipts, item
        example=GoodsQuantityTests().snapshot()
        rows=receipts(example,{'CT1':[item('Steel A','40'),item('Steel B','60')],
                               'IV1':[item('Steel A','50'),item('Steel B','50')]})
        self.install_payee_receipts(documents=[d for d in example.documents if d.doc_code in {'CT1','IV1'}],review_scope=False)
        with self.sessions() as db:
            for doc in db.query(models.Document).filter(models.Document.doc_code.in_(['CT1','IV1'])):
                path=self.receipts/(doc.fields['_parsing']['run_id']+'.json')
                run=json.loads(path.read_text(encoding='utf-8'))
                field=next(f for f in run['result']['documents'][0]['fields'] if f['key']=='line_items')
                field.update(deepcopy(next(r for r in rows if r['doc_code']==doc.doc_code)['fields'][0]))
                path.write_text(json.dumps(run),encoding='utf-8')
        result=self.start()
        findings={f['id']:f for f in result['report']['findings']}
        self.assertEqual([findings[key]['status'] for key in ['T09','T09:item:0','T09:item:1']],['fail','fail','pass'])
        self.assertTrue(any(e['field'].startswith('_records.line_items[') and e['page']==1
                            for e in findings['T09:item:0']['evidence']))
        reloaded=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertEqual(reloaded['report'],result['report'])
        self.assertFalse(reloaded['stale'])
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code='IV1').one()
            fields=deepcopy(doc.fields);fields['line_items'][0]['quantity']='39';doc.fields=fields
            db.commit()
        changed=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertTrue(changed['stale'])
        self.assertEqual(changed['report'],result['report'])
        updated=self.start()
        root=next(f for f in updated['report']['findings'] if f['id']=='T09')
        self.assertEqual((root['status'],root['route']),('pending','facts'))
        self.assertNotEqual(updated['input_digest'],result['input_digest'])

    def test_item_prices_require_current_receipts_and_independent_terms_scope(self):
        from copy import deepcopy
        from tests.test_business_review_trade_prices import price_snapshot
        example,rows=price_snapshot()
        self.install_payee_receipts(documents=[d for d in example.documents if d.doc_code in {'CT1','IV1'}])
        with self.sessions() as db:
            for doc in db.query(models.Document).filter(models.Document.doc_code.in_(['CT1','IV1'])):
                path=self.receipts/(doc.fields['_parsing']['run_id']+'.json')
                run=json.loads(path.read_text(encoding='utf-8'))
                field=next(f for f in run['result']['documents'][0]['fields'] if f['key']=='line_items')
                field.update(deepcopy(next(r for r in rows if r['doc_code']==doc.doc_code)['fields'][0]))
                path.write_text(json.dumps(run),encoding='utf-8')
        result=self.start()
        f={f['id']:f for f in result['report']['findings']}
        self.assertEqual([f[key]['status'] for key in ('T10','T10:item:0','T10:item:1')],['fail','pass','fail'])
        self.assertTrue(any(e['field']=='_records.line_items[1].unit_price:0' for e in f['T10:item:1']['evidence']))
        reloaded=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertEqual(result['report'],reloaded['report'])
        self.assertFalse(reloaded['stale'])
        self.assertEqual(self.client.post(self.base+'/business-review/dispose',headers=self.headers['review'],json={
            'input_digest':result['input_digest'],'revision':result['revision'],'finding_id':'T10:item:1',
            'decision':'pass','reason':'不能覆盖已确定的固定单价差异',
            'evidence_refs':[e['ref'] for e in f['T10:item:1']['evidence'] if e['field']=='_records.line_items[1].unit_price:0']}).status_code,409)
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code='IV1').one()
            fields=deepcopy(doc.fields);fields['line_items'][1]['unit_price']='2';doc.fields=fields;db.commit()
        stale=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertTrue(stale['stale'])
        self.assertEqual(stale['report'],result['report'])
        updated=self.start()
        root=next(f for f in updated['report']['findings'] if f['id']=='T10')
        self.assertEqual((root['status'],root['route']),('pending','facts'))

    def test_authentication_roles_and_task_scope(self):
        self.assertEqual(self.client.get(self.base+"/business-review").status_code,401)
        self.assertEqual(self.client.get(self.base+"/business-review",headers=self.headers["other"]).status_code,403)
        self.assertEqual(self.client.post(self.base+"/business-review/run",headers=self.headers["owner"]).status_code,403)

    def test_waybill_party_is_reviewed_and_cannot_be_hidden_by_core_names(self):
        from tests.test_business_review import fact
        from app.business_review.dataset import gold_snapshot
        example=gold_snapshot('8');fact(example,'BL1','seller','Synthetic different shipper')
        self.install_payee_receipts(documents=[d for d in example.documents if d.doc_code in {'CT1','IV1','PI1','BL1'}],review_scope=False)
        result=self.start()
        finding=next(f for f in result['report']['findings'] if f['id']=='T05')
        self.assertEqual((finding['status'],finding['route']),('pending','semantic'))
        self.assertIn('Synthetic different shipper',finding['reason'])
        self.assertTrue({'CT1.seller','IV1.seller','PI1.payee','BL1.seller'}<={e['ref'] for e in finding['evidence']})
        reloaded=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertEqual(reloaded['report'],result['report']);self.assertFalse(reloaded['stale'])
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code='BL1').one()
            path=self.receipts/(doc.fields['_parsing']['run_id']+'.json')
            run=json.loads(path.read_text(encoding='utf-8'));run['owner_id']=-1
            path.write_text(json.dumps(run),encoding='utf-8')
        stale=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertTrue(stale['stale']);self.assertEqual(stale['report'],result['report'])
        updated=self.start();finding=next(f for f in updated['report']['findings'] if f['id']=='T05')
        self.assertEqual((finding['status'],finding['route']),('pending','facts'))
        self.assertIn('BL1.seller',finding['reason'])
        self.assertEqual(self.client.post(self.base+'/complete',headers=self.headers['review'],json={'comment':'单据主体尚缺核实'}).status_code,409)

    def install_term_receipts(self, currency='USD'):
        from tests.test_business_review_terms import term_fixture
        example, documents = term_fixture(currency=currency)
        with self.sessions() as db:
            task = db.query(models.ReviewTask).one()
            task.borrower = example.borrower
            task.drawdown_currency = currency
            task.drawdown_amount = example.drawdown_amount
            for original in documents:
                code = original['doc_code']; pdf = self.uploads / f'{code}.pdf'
                pdf.write_bytes(b'%PDF-1.4\nsynthetic-scoped-terms-api')
                original['pdf_file'] = f'uploads/{code}.pdf'
                original['source_sha256'] = hashlib.sha256(pdf.read_bytes()).hexdigest()
                run_id = uuid.uuid4().hex
                (self.receipts / f'{run_id}.json').write_text(json.dumps(dict(id=run_id,
                    owner_id=task.submitted_by, state='completed', result={'documents': [original]})), encoding='utf-8')
                doc = next((d for d in task.documents if d.doc_code == code), None)
                if doc is None:
                    doc = models.Document(doc_code=code, type_code=original['type_code'], field_sources={})
                    task.documents.append(doc)
                doc.fields = {**{f['key']: f['value'] for f in original['fields']}, '_parsing': {'run_id': run_id}}
                doc.pdf_file = original['pdf_file']
            db.commit()

    def test_receipt_scoped_terms_survive_api_and_unaudited_edit_invalidates_the_scope(self):
        from copy import deepcopy
        self.install_term_receipts()
        before = self.start()
        item = next(f for f in before['report']['findings'] if f['id'] == 'A07')
        self.assertEqual(item['status'], 'pass')
        self.assertTrue(any('_records.facility_terms' in e['ref'] for e in item['evidence']))
        with self.sessions() as db:
            document = db.query(models.Document).filter_by(doc_code='F1').one()
            changed = deepcopy(document.fields)
            changed['facility_terms'][0]['clause_text'] += ' Unverified amendment.'
            document.fields = changed; db.commit()
        current = self.client.get(self.base + '/business-review', headers=self.headers['review']).json()
        self.assertTrue(current['stale'])
        after = self.start()
        self.assertNotEqual(after['input_digest'], before['input_digest'])
        item = next(f for f in after['report']['findings'] if f['id'] == 'A07')
        self.assertEqual((item['status'], item['route']), ('pending', 'facts'))
        self.assertEqual(self.client.post(self.base + '/complete', headers=self.headers['review'],
                                         json={'comment': '未核实条款不能完成'}).status_code, 409)

    def test_currency_difference_from_current_schedule_cannot_be_disposed_as_pass(self):
        self.install_term_receipts(currency='CNY')
        before = self.start()
        item = next(f for f in before['report']['findings'] if f['id'] == 'A07')
        self.assertEqual(item['status'], 'fail')
        response = self.client.post(self.base + '/business-review/dispose', headers=self.headers['review'], json={
            'input_digest': before['input_digest'], 'revision': before['revision'], 'finding_id': 'A07',
            'decision': 'pass', 'reason': '不能豁免当前明确的允许提款币种差异',
            'evidence_refs': [e['ref'] for e in item['evidence']]})
        self.assertEqual(response.status_code, 409, response.text)

    def test_review_is_idempotent_persistent_and_blocks_completion(self):
        before=self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"test"})
        self.assertEqual(before.status_code,409,before.text)
        run=self.start();again=self.start();self.assertEqual(run["id"],again["id"])
        f=next(f for f in run["report"]["findings"] if f["rule_id"]=="B01")
        self.assertEqual(f["status"],"fail")
        self.assertEqual(self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()["id"],run["id"])
        after=self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"仍然存在异常不能归档"})
        self.assertEqual(after.status_code,409)

    def test_hard_failure_cannot_be_overridden_and_weak_reasons_rejected(self):
        run=self.start()
        payload={"input_digest":run["input_digest"],"revision":run["revision"],"finding_id":"B01", "decision":"pass",
                 "reason":"人工核对原件金额仍然存在差异", "evidence_refs":["D1.amount"]}
        r=self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json=payload)
        self.assertEqual(r.status_code,409,r.text)
        payload["reason"]=" "*20
        self.assertEqual(self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json=payload).status_code,422)

    def test_decision_release_change_invalidates_current_report(self):
        from app.business_review.decision import UnavailableDecision
        run = self.start()
        replacement = UnavailableDecision(fingerprint="a" * 64)
        with patch("app.business_review.decision_service.configured_decision", return_value=replacement):
            current = self.client.get(self.base + "/business-review", headers=self.headers["review"])
            self.assertEqual(current.status_code, 200, current.text)
            self.assertTrue(current.json()["stale"])
            self.assertNotEqual(current.json()["current_input_digest"], run["input_digest"])
            completion = self.client.post(self.base + "/complete", headers=self.headers["review"],
                                          json={"comment": "模型版本变化后必须重新审核"})
            self.assertEqual(completion.status_code, 409, completion.text)

    def test_correction_audited_invalidates_version_and_old_write_rejected(self):
        run=self.start()
        payload={"input_digest":run["input_digest"],"doc_code":"PI1","field":"amount","value":"12000000.00",
                 "reason":"已核对原件第1页金额并纠正识别", "page":1,"quote":"CNY 12,000,000.00"}
        r=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json=payload)
        self.assertEqual(r.status_code,200,r.text)
        current=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertTrue(current["stale"])
        self.assertEqual(self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json=payload).status_code,409)
        new=self.start();self.assertNotEqual(run["id"],new["id"])
        self.assertEqual(next(f for f in new["report"]["findings"] if f["rule_id"]=="B01")["status"],"pass")
        with self.sessions() as db:self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind="field_correction").count(),1)

    def test_scalar_correction_requires_an_existing_page_and_meaningful_quote(self):
        run=self.start()
        payload=dict(input_digest=run['input_digest'],doc_code='PI1',field='amount',value='12000000.00',
                     reason='合成用例核读当前支付原件后更正实际金额',page=1,quote='Synthetic amount 12000000.00')
        invalid=[dict(page=p) for p in (0,-1,2,True,'1',1.5)] + [dict(quote=' \n\t')]
        for change in invalid:
            with self.subTest(change=change):
                response=self.client.post(self.base+'/business-review/correct',headers=self.headers['review'],json={**payload,**change})
                self.assertEqual(response.status_code,422,response.text)
        current=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertFalse(current['stale'])
        with self.sessions() as db:
            self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind='field_correction').count(),0)
            self.assertEqual(db.query(models.Document).filter_by(doc_code='PI1').one().fields['amount'],'440593.46')

    def test_unreadable_pdf_cannot_support_a_scalar_correction(self):
        (self.uploads/'PI1.pdf').write_bytes(b'%PDF-1.4 invalid synthetic document')
        current=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        response=self.client.post(self.base+'/business-review/correct',headers=self.headers['review'],json=dict(
            input_digest=current['current_input_digest'],doc_code='PI1',field='amount',value='12000000.00',
            reason='损坏原件不能由填写页码恢复为可信人工核读',page=1,quote='Synthetic amount 12000000.00'))
        self.assertEqual(response.status_code,422,response.text)
        with self.sessions() as db:self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind='field_correction').count(),0)

    def test_legacy_correction_with_bad_locator_is_not_trusted(self):
        for page,quote in ((2,'Synthetic amount 12000000.00'),(True,'Synthetic amount 12000000.00'),
                           ('1','Synthetic amount 12000000.00'),(1,' \t\n')):
            with self.subTest(page=page,quote=quote):
                with self.sessions() as db:
                    task=db.query(models.ReviewTask).one();doc=db.query(models.Document).filter_by(doc_code='PI1').one()
                    aid=uuid.uuid4().hex
                    doc.fields={**doc.fields,'amount':'12000000.00'}
                    doc.field_sources={'amount':dict(review_audit_id=aid)}
                    db.add(BusinessReviewAudit(id=aid,task_id=task.id,user_id=1,kind='field_correction',
                        reason='模拟旧版本已写入但页码或原文定位无效的历史核读',data=dict(doc_code=doc.doc_code,
                        field='amount',after='12000000.00',page=page,quote=quote,pdf_file=doc.pdf_file,
                        file_sha256=hashlib.sha256((self.uploads/'PI1.pdf').read_bytes()).hexdigest())))
                    db.commit()
                result=self.start()
                finding=next(f for f in result['report']['findings'] if f['id']=='B01')
                self.assertEqual((finding['status'],finding['route']),('pending','facts'))
                self.assertEqual(next(e for e in finding['evidence'] if e['ref']=='PI1.amount')['verification'],'unknown')

    def test_disposition_uses_revision_and_preserves_original_audit(self):
        initial=self.start()
        corrected=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json={
            "input_digest":initial["input_digest"],"doc_code":"PI1","field":"amount_in_words","value":"人民币肆拾肆万零伍佰玖拾叁元肆角陆分",
            "reason":"已核读支付指令原件金额大写完整内容","page":1,"quote":"人民币肆拾肆万零伍佰玖拾叁元肆角陆分"})
        self.assertEqual(corrected.status_code,200,corrected.text)
        run=self.start()
        payload={"input_digest":run["input_digest"],"revision":run["revision"],"finding_id":"B02", "decision":"pass",
                 "reason":"复核原件确认支付大写与币种金额一致", "evidence_refs":["PI1.amount","PI1.currency","PI1.amount_in_words"]}
        r=self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json=payload)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json=payload).status_code,409)
        audit=self.client.get(self.base+"/business-review/audit",headers=self.headers["review"]).json()
        disposition=next(a for a in audit if a["kind"]=="disposition")
        self.assertEqual(disposition["data"]["before"]["status"],"pending")
        self.assertEqual({e["ref"] for e in disposition["data"]["after"]["evidence"]},set(payload["evidence_refs"]))

    def test_unrelated_evidence_cannot_clear_missing_facts_or_external_checks(self):
        run=self.start()
        for finding_id in ("A01","B02","T02V"):
            payload={"input_digest":run["input_digest"],"revision":run["revision"],"finding_id":finding_id,"decision":"pass",
                     "reason":"测试无关的提款金额不能作为本项放行依据","evidence_refs":["D1.amount"]}
            r=self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json=payload)
            self.assertEqual(r.status_code,422,r.text)
        with self.sessions() as db:self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind="disposition").count(),0)

    def test_http_cannot_forge_gold_or_reviewer_verification(self):
        with self.sessions() as db:
            d=db.query(models.Document).filter_by(doc_code="PI1").one()
            d.fields={k:v for k,v in d.fields.items() if k!="_parsing"}
            d.field_sources={key:{"page":1,"quote":str(value),"confidence":1,"verification":"gold_manual","review_audit_id":"invented"}
                             for key,value in d.fields.items()};db.commit()
        run=self.start()
        self.assertEqual(next(f for f in run["report"]["findings"] if f["rule_id"]=="B01")["status"],"pending")

    def test_receipt_is_bound_to_owner_current_value_and_pdf_bytes(self):
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one();task.submitted_by=db.query(models.User).filter_by(username="other").one().id;db.commit()
        self.assertEqual(next(f for f in self.start()["report"]["findings"] if f["rule_id"]=="B01")["status"],"pending")

    def install_facility_receipts(self):
        from tests.test_business_review_facility import fixture
        example,documents=fixture()
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one()
            task.borrower=example.borrower;task.drawdown_currency=example.drawdown_currency;task.drawdown_amount=1000.0
            for original in documents:
                code=original["doc_code"]
                pdf=self.uploads/f"{code}.pdf";pdf.write_bytes(b"%PDF-1.4\nsynthetic-facility-api")
                original.update(pdf_file=f"uploads/{code}.pdf",source_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest())
                run_id=uuid.uuid4().hex
                (self.receipts/f"{run_id}.json").write_text(json.dumps(dict(id=run_id,owner_id=task.submitted_by,
                    state="completed",result={"documents":[original]})),encoding="utf-8")
                doc=next((d for d in task.documents if d.doc_code==code),None)
                if not doc:
                    doc=models.Document(doc_code=code,type_code=original["type_code"],field_sources={})
                    task.documents.append(doc)
                doc.fields={f["key"]:f["value"] for f in original["fields"]}
                doc.fields={**doc.fields,"_parsing":{"run_id":run_id}}
                doc.pdf_file=original["pdf_file"]
            db.commit()

    def install_payee_receipts(self, payment_terms=None, documents=None, review_scope=True):
        from tests.test_business_review_payee import payee_snapshot
        if documents is None:documents=[d for d in payee_snapshot().documents if d.doc_code in {"CT1","IV1","PI1"}]
        if payment_terms is not None:
            next(d for d in documents if d.doc_code=="CT1").fields["payment_terms"]=payment_terms
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one()
            for example in documents:
                code=example.doc_code;pdf=self.uploads/f"{code}.pdf"
                self.write_scope_pdf(pdf)
                run_id=uuid.uuid4().hex
                original=dict(doc_code=code,type_code=example.type_code,pdf_file=f"uploads/{code}.pdf",
                    source_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),fields=[
                        dict(key=key,value=value,status="accepted",confidence=.99,
                            source={"page":1,"quote":str(value)}) for key,value in example.fields.items()])
                (self.receipts/f"{run_id}.json").write_text(json.dumps(dict(id=run_id,owner_id=task.submitted_by,
                    state="completed",result={"documents":[original]})),encoding="utf-8")
                doc=next((d for d in task.documents if d.doc_code==code),None)
                if doc is None:
                    doc=models.Document(doc_code=code,type_code=example.type_code,field_sources={})
                    task.documents.append(doc)
                doc.fields={**example.fields,"_parsing":{"run_id":run_id}}
                doc.pdf_file=original["pdf_file"]
            db.commit()
        if review_scope:
            for example in documents:
                if example.type_code not in {"COMMERCIAL_CONTRACT","COMMERCIAL_ORDER","PROFORMA_INVOICE"}:continue
                current=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
                response=self.client.post(self.base+"/business-review/terms-scope",headers=self.headers["review"],json={
                    "input_digest":current["current_input_digest"],"doc_code":example.doc_code,
                    "all_pages_checked":True,"references":"none","clauses":example.fields.get("payment_terms") or "Synthetic complete terms: no payment clause",
                    "page":1,"quote":"Synthetic full-document scope, not a real extraction accuracy sample",
                    "reason":"合成用例单独通过审核人接口核读完整条款，不信任OCR完整性自报"})
                self.assertEqual(response.status_code,200,response.text)

    @staticmethod
    def write_scope_pdf(path):
        # Valid one-page synthetic PDF: test actual metadata, not a forged count.
        objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                 b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>']
        data=bytearray(b'%PDF-1.4\n');offsets=[0]
        for i,obj in enumerate(objects,1):
            offsets.append(len(data));data.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
        start=len(data);data.extend(b'xref\n0 4\n0000000000 65535 f \n')
        for offset in offsets[1:]:data.extend(f'{offset:010d} 00000 n \n'.encode())
        data.extend(f'trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode())
        path.write_bytes(data)

    def scope_payload(self, **changes):
        current=self.client.get(self.base+"/business-review",headers=self.headers['review']).json()
        return dict(input_digest=current['current_input_digest'],doc_code='CT1',all_pages_checked=True,
            references='none',clauses='T/T',page=1,quote='Synthetic full contract T/T',
            reason='合成用例独立核读整份原件及引用条款，校验审核留痕',**changes)

    def test_trade_scope_requires_reviewer_actual_pages_and_strict_values(self):
        self.install_payee_receipts(payment_terms='T/T',review_scope=False)
        before=self.start()
        self.assertEqual(next(f for f in before['report']['findings'] if f['id']=='T13')['route'],'facts')
        payload=self.scope_payload()
        for change,status,role in [({},403,'owner'),({'all_pages_checked':'true'},422,'review'),
                                   ({'page':2},422,'review'),({'page':True},422,'review')]:
            response=self.client.post(self.base+'/business-review/terms-scope',headers=self.headers[role],json={**payload,**change})
            self.assertEqual(response.status_code,status,response.text)
        response=self.client.post(self.base+'/business-review/terms-scope',headers=self.headers['review'],json=payload)
        self.assertEqual(response.status_code,200,response.text)
        after=self.start();self.assertNotEqual(before['input_digest'],after['input_digest'])
        f=next(f for f in after['report']['findings'] if f['id']=='T13')
        self.assertEqual(f['status'],'pass')
        scope=next(e for e in f['evidence'] if e['field']=='trade_terms_scope')
        self.assertEqual(scope['verification'],'reviewer');self.assertEqual(scope['value']['page_count'],1)

    def test_missing_back_terms_can_be_recorded_but_never_complete_the_item(self):
        self.install_payee_receipts(payment_terms='T/T',review_scope=False)
        payload=self.scope_payload();payload['references']='missing'
        response=self.client.post(self.base+'/business-review/terms-scope',headers=self.headers['review'],json=payload)
        self.assertEqual(response.status_code,200,response.text)
        report=self.start();f=next(f for f in report['report']['findings'] if f['id']=='T13')
        self.assertEqual((f['status'],f['route']),('pending','facts'))
        self.assertEqual(self.client.post(self.base+'/complete',headers=self.headers['review'],json={'comment':'引用背面条款缺失须先补件'}).status_code,409)

    def test_scope_is_invalidated_by_replaced_original_and_unaudited_edits(self):
        self.install_payee_receipts(payment_terms='T/T')
        before=self.start()
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code='CT1').one()
            scope={**doc.fields['trade_terms_scope'],'clauses':'T/T, unverified replacement'}
            doc.fields={**doc.fields,'trade_terms_scope':scope};db.commit()
        after=self.start();f=next(f for f in after['report']['findings'] if f['id']=='T13')
        self.assertEqual(f['route'],'facts')
        self.assertNotEqual(before['input_digest'],after['input_digest'])
        pdf=self.uploads/'CT1.pdf';pdf.write_bytes(pdf.read_bytes()+b'\n% changed material version\n')
        current=self.client.get(self.base+'/business-review',headers=self.headers['review']).json()
        self.assertTrue(current['stale'])

    def test_generic_correction_cannot_forge_the_scope_file_or_page_count(self):
        self.install_payee_receipts(payment_terms='T/T')
        before=self.start()
        with self.sessions() as db:scope=dict(db.query(models.Document).filter_by(doc_code='CT1').one().fields['trade_terms_scope'])
        for change in ({'file_sha256':'0'*64},{'page_count':2},{'all_pages_checked':'true'}):
            response=self.client.post(self.base+'/business-review/correct',headers=self.headers['review'],json={
                'input_digest':before['input_digest'],'doc_code':'CT1','field':'trade_terms_scope','value':{**scope,**change},
                'page':1,'quote':'Synthetic complete terms','reason':'合成用例验证不能伪造当前文件摘要和页数'})
            self.assertEqual(response.status_code,422,response.text)

    def test_date_correction_invalidates_report_and_fixed_violation_cannot_be_waived(self):
        from tests.test_business_review_dates import timing_snapshot
        self.install_payee_receipts(documents=timing_snapshot("T/T after shipment").documents)
        before=self.start()
        self.assertEqual(next(f for f in before["report"]["findings"] if f["id"]=="T04:contract:IV1")["status"],"pass")
        response=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json={
            "input_digest":before["input_digest"],"doc_code":"IV1","field":"date","value":"2025-12-31",
            "reason":"合成用例核对发票日期后发现发票早于合同日期","page":1,"quote":"2025-12-31"})
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()["stale"])
        after=self.start();item=next(f for f in after["report"]["findings"] if f["id"]=="T04:contract:IV1")
        self.assertEqual(item["status"],"fail")
        response=self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json={
            "input_digest":after["input_digest"],"revision":after["revision"],"finding_id":item["id"],"decision":"pass",
            "reason":"确定性日期差异须更正或补证不能人工直接豁免通过","evidence_refs":[e["ref"] for e in item["evidence"]]})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"日期差异未解决不能完成"}).status_code,409)

    def test_unreceipted_date_edit_stays_pending_instead_of_becoming_a_definite_failure(self):
        from tests.test_business_review_dates import timing_snapshot
        self.install_payee_receipts(documents=timing_snapshot("T/T").documents)
        before=self.start()
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code="IV1").one()
            doc.fields={**doc.fields,"date":"2025-12-31"};db.commit()
        after=self.start()
        self.assertNotEqual(before["input_digest"],after["input_digest"])
        item=next(f for f in after["report"]["findings"] if f["id"]=="T04:contract:IV1")
        self.assertEqual((item["status"],item["route"]),("pending","facts"))

    def test_default_calendar_deadline_needs_independent_clause_checks_then_compares_boundary(self):
        from tests.test_business_review_dates import timing_snapshot
        self.install_payee_receipts(documents=timing_snapshot().documents)
        run=self.start()
        self.assertEqual(next(f for f in run["report"]["findings"] if f["id"]=="T04")["route"],"facts")
        for code,field,value in (("CT1","payment_terms_absence_checked",True),("IV1","payment_terms_absence_checked",True),
                                 ("D1","drawdown_date","2026-05-01")):
            response=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json={
                "input_digest":run["input_digest"],"doc_code":code,"field":field,"value":value,
                "reason":"合成用例独立核读支付条款及日期验证日历月边界","page":1,
                "quote":"独立核查整份原件条款与签署页，记录本用例的核查范围"})
            self.assertEqual(response.status_code,200,response.text)
            run=self.start();root=next(f for f in run["report"]["findings"] if f["id"]=="T04")
            expected="pending" if code=="CT1" else "pass" if code=="IV1" else "fail"
            self.assertEqual(root["status"],expected)
        self.assertIn("2026-04-30",root["reason"])
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"账期超出日历月边界不能完成"}).status_code,409)

    def test_payment_method_correction_invalidates_report_and_strong_difference_cannot_be_waived(self):
        self.install_payee_receipts(payment_terms="T/T");before=self.start()
        finding=next(f for f in before["report"]["findings"] if f["id"]=="T13")
        self.assertEqual(finding["status"],"pass")
        self.assertEqual({e["ref"] for e in finding["evidence"]},{"CT1.contract_no","CT1.payment_terms","CT1.trade_terms_scope"})
        response=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json={
            "input_digest":before["input_digest"],"doc_code":"CT1","field":"payment_terms","value":"L/C",
            "reason":"合成场景模拟审核人核读完整合同后更正支付方式","page":1,"quote":"L/C"})
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()["stale"])
        after=self.start()
        self.assertEqual(next(f for f in after["report"]["findings"] if f["id"]=="T13")["status"],"fail")
        response=self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json={
            "input_digest":after["input_digest"],"revision":after["revision"],"finding_id":"T13","decision":"pass",
            "reason":"确定不在原表范围的支付方式不可人工豁免通过","evidence_refs":["CT1.contract_no","CT1.payment_terms"]})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"支付方式差异仍未处理不能完成"}).status_code,409)
        audits=self.client.get(self.base+"/business-review/audit",headers=self.headers["review"]).json()
        self.assertTrue(any(a["kind"]=="field_correction" and a["data"]["field"]=="payment_terms" for a in audits))

    def test_payment_method_without_current_server_receipt_is_not_a_definite_difference(self):
        self.install_payee_receipts(payment_terms="T/T");before=self.start()
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code="CT1").one()
            doc.fields={**doc.fields,"payment_terms":"L/C"};db.commit()
        after=self.start();self.assertNotEqual(before["input_digest"],after["input_digest"])
        finding=next(f for f in after["report"]["findings"] if f["id"]=="T13")
        self.assertEqual((finding["status"],finding["route"]),("pending","facts"))

    def test_payment_clause_absence_requires_its_own_reviewed_boolean_and_restarts_the_version(self):
        self.install_payee_receipts();before=self.start()
        def correct_field(run,field,value):
            response=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json={
                "input_digest":run["input_digest"],"doc_code":"CT1","field":field,"value":value,
                "reason":"合成用例中独立核读合同原件完整条款后记录核查结论","page":1,
                "quote":"核查完整合同条款及签署部分，本记录不代表未提取到条款即不存在"})
            self.assertEqual(response.status_code,200,response.text)
            return self.start()
        generic=correct_field(before,"optional_fields_checked",True)
        self.assertEqual(next(f for f in generic["report"]["findings"] if f["id"]=="T13")["status"],"pending")
        not_boolean=correct_field(generic,"payment_terms_absence_checked","true")
        self.assertEqual(next(f for f in not_boolean["report"]["findings"] if f["id"]=="T13")["status"],"pending")
        confirmed=correct_field(not_boolean,"payment_terms_absence_checked",True)
        finding=next(f for f in confirmed["report"]["findings"] if f["id"]=="T13")
        self.assertEqual(finding["status"],"not_applicable")
        self.assertIn("CT1.payment_terms_absence_checked",{e["ref"] for e in finding["evidence"]})
        self.assertNotEqual(confirmed["input_digest"],not_boolean["input_digest"])
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"本项不适用仍不能跳过其他未决"}).status_code,409)

    def test_payee_account_correction_is_versioned_and_definite_mismatch_cannot_be_waived(self):
        self.install_payee_receipts();before=self.start()
        self.assertEqual(next(f for f in before["report"]["findings"] if f["id"]=="T12")["status"],"pass")
        correction=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json={
            "input_digest":before["input_digest"],"doc_code":"PI1","field":"payee_account","value":"001234AC90",
            "reason":"合成用例模拟核读原件后修正收款账号","page":1,"quote":"001234AC90"})
        self.assertEqual(correction.status_code,200,correction.text)
        self.assertTrue(self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()["stale"])
        after=self.start();finding=next(f for f in after["report"]["findings"] if f["id"]=="T12")
        self.assertEqual(finding["status"],"fail")
        payload={"input_digest":after["input_digest"],"revision":after["revision"],"finding_id":"T12","decision":"pass",
            "reason":"测试账号的确定差异不可通过人工讨论豁免","evidence_refs":["CT1.payee_account","PI1.payee_account"]}
        self.assertEqual(self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json=payload).status_code,409)
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"仍有账户差异不能归档"}).status_code,409)

    def test_payee_account_changed_without_current_receipt_cannot_be_a_verified_difference(self):
        self.install_payee_receipts();before=self.start()
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code="PI1").one()
            doc.fields={**doc.fields,"payee_account":"001234AC90"};db.commit()
        current=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertTrue(current["stale"])
        after=self.start();finding=next(f for f in after["report"]["findings"] if f["id"]=="T12")
        self.assertEqual((finding["status"],finding["route"]),("pending","facts"))

    def test_receipt_bound_structured_limit_is_used_and_changed_original_invalidates_it(self):
        self.install_facility_receipts()
        before=self.start()
        limit=next(f for f in before["report"]["findings"] if f["id"]=="A08")
        self.assertEqual(limit["status"],"pass")
        self.assertTrue({2,3,8}.issubset({e["page"] for e in limit["evidence"]}))
        self.assertTrue(any("_records.borrower_allocations" in e["ref"] for e in limit["evidence"]))
        (self.uploads/"F1.pdf").write_bytes(b"%PDF-1.4\nreplaced-facility-original")
        stale=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertTrue(stale["stale"])
        after=self.start()
        limit=next(f for f in after["report"]["findings"] if f["id"]=="A08")
        self.assertEqual(limit["status"],"pending")
        self.assertIn("有效解析回执",limit["reason"])

    def test_operator_cached_ready_context_cannot_bypass_current_receipt_facts(self):
        self.install_facility_receipts()
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code="F1").one()
            allocation=[{**doc.fields["borrower_allocations"][0],"amount":"99999999"}]
            doc.fields={**doc.fields,"borrower_allocations":allocation,
                "_parsing":{**doc.fields["_parsing"],"facility_context":{"status":"ready",
                    "nominal_limit":{"amount":"99999999","currency":"USD"},"selection":None}}}
            db.commit()
        run=self.start()
        self.assertEqual(next(f for f in run["report"]["findings"] if f["id"]=="A08")["status"],"pending")
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one();task.submitted_by=db.query(models.User).filter_by(username="owner").one().id;db.commit()
        (self.uploads/"PI1.pdf").write_bytes(b"%PDF-1.4 replaced original")
        self.assertEqual(next(f for f in self.start()["report"]["findings"] if f["rule_id"]=="B01")["status"],"pending")

    def test_failed_run_can_retry_same_version_without_duplicate_results(self):
        with patch("app.routers.business_review.run_review",new=AsyncMock(side_effect=RuntimeError("test-only"))):
            response=self.client.post(self.base+"/business-review/run",headers=self.headers["review"])
        self.assertEqual(response.status_code,503,response.text)
        previous=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertEqual(previous["status"],"failed")
        retried=self.start()
        self.assertEqual(retried["id"],previous["id"])
        self.assertEqual(retried["status"],"completed")
        self.assertEqual(retried["revision"],previous["revision"]+1)

    def retry_payload(self, run):
        return {"input_digest":run["input_digest"],"revision":run["revision"],"reason":"模型服务恢复后重试本次待处理审核项"}

    def with_amount_words(self):
        initial=self.start()
        r=self.client.post(self.base+"/business-review/correct",headers=self.headers["review"],json={
            "input_digest":initial["input_digest"],"doc_code":"PI1","field":"amount_in_words",
            "value":"人民币肆拾肆万零伍佰玖拾叁元肆角陆分","reason":"核读支付指令原件并补全大写金额字段",
            "page":1,"quote":"人民币肆拾肆万零伍佰玖拾叁元肆角陆分"})
        self.assertEqual(r.status_code,200,r.text)
        return self.start()

    def test_pending_retry_updates_only_pending_items_and_archives_previous_report(self):
        before=self.with_amount_words()
        calls=[]
        class RecoveredLLM:
            async def judge(self,snapshot,finding):
                calls.append(finding.id)
                if finding.id=="B02":
                    return ModelJudgment(status="pass",reason="核对当前支付金额与中文大写金额一致",
                        evidence_refs=["PI1.amount","PI1.currency","PI1.amount_in_words"],model_version="retry-test-only")
        async def execute(snapshot,**kwargs):return await run_graph(snapshot,llm=RecoveredLLM(),**kwargs)
        with patch("app.routers.business_review.run_review",side_effect=execute):
            r=self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=self.retry_payload(before))
        self.assertEqual(r.status_code,200,r.text)
        after=r.json();findings={f["id"]:f for f in after["report"]["findings"]}
        self.assertEqual(after["revision"],before["revision"]+1)
        self.assertEqual(findings["B02"]["status"],"pass")
        self.assertEqual(findings["B01"],next(f for f in before["report"]["findings"] if f["id"]=="B01"))
        self.assertEqual(calls,["B02"])
        self.assertFalse(after["report"]["ready_to_complete"])
        audit=self.client.get(self.base+"/business-review/audit",headers=self.headers["review"]).json()
        archive=next(a for a in audit if a["kind"]=="retry_started")
        self.assertEqual(archive["data"]["previous_report"],before["report"])
        self.assertNotIn("B01",archive["data"]["target_ids"])
        self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=self.retry_payload(before)).status_code,409)

    def test_retry_preserves_human_disposition_without_calling_model_for_it(self):
        before=self.with_amount_words()
        response=self.client.post(self.base+"/business-review/dispose",headers=self.headers["review"],json={
            "input_digest":before["input_digest"],"revision":before["revision"],"finding_id":"B02","decision":"pass",
            "reason":"独立复核原件确认大写与支付金额相符","evidence_refs":["PI1.amount","PI1.currency","PI1.amount_in_words"]})
        self.assertEqual(response.status_code,200,response.text)
        before=response.json()
        calls=[]
        class ShouldNotBeAsked:
            async def judge(self,snapshot,finding):calls.append(finding.id);return None
        async def execute(snapshot,**kwargs):return await run_graph(snapshot,llm=ShouldNotBeAsked(),**kwargs)
        with patch("app.routers.business_review.run_review",side_effect=execute):
            response=self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=self.retry_payload(before))
        self.assertEqual(response.status_code,200,response.text)
        human=next(f for f in response.json()["report"]["findings"] if f["id"]=="B02")
        self.assertEqual(human,next(f for f in before["report"]["findings"] if f["id"]=="B02"))
        self.assertEqual(human["lane"],"human")
        self.assertNotIn("B02",calls)

    def test_retry_failure_keeps_old_report_and_can_resume_with_current_revision(self):
        before=self.start()
        with patch("app.routers.business_review.run_review",new=AsyncMock(side_effect=RuntimeError("test-only"))):
            response=self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=self.retry_payload(before))
        self.assertEqual(response.status_code,503,response.text)
        failed=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertEqual(failed["status"],"failed")
        self.assertEqual(failed["report"],before["report"])
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"失败报告不能归档"}).status_code,409)
        after=self.start()
        self.assertEqual(after["revision"],failed["revision"]+1)
        self.assertEqual(after["status"],"completed")

    def test_retry_rejects_roles_bad_reasons_stale_input_and_returned_tasks(self):
        before=self.start();payload=self.retry_payload(before)
        for who in ("owner","other"):
            self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers[who],json=payload).status_code,403)
        self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json={**payload,"reason":" "*20}).status_code,422)
        self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json={**payload,"preserved":[]}).status_code,422)
        self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json={**payload,"input_digest":"old"}).status_code,409)
        self.returned_task_digest()
        self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=payload).status_code,409)
        with self.sessions() as db:self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind="retry_started").count(),0)

    def test_retry_rejects_archived_tasks_and_reports_without_pending_items(self):
        before=self.start();payload=self.retry_payload(before)
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one();task.status=models.TaskStatus.COMPLETED;db.commit()
        self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=payload).status_code,409)
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one();task.status=models.TaskStatus.TO_RECHECK
            row=db.get(BusinessReviewRun,before["id"])
            data=json.loads(json.dumps(row.report))
            for f in data["findings"]:
                if f["status"]=="pending":f["status"]="not_applicable"
            row.report=data;db.commit()
        self.assertEqual(self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=payload).status_code,409)

    def test_running_revision_rejects_another_retry_and_manual_disposition(self):
        before=self.start();payload=self.retry_payload(before)
        statuses=[]
        async def execute_without_lifespan(snapshot,**kwargs):
            # Construct without entering lifespan: leave deployment DB untouched.
            other=TestClient(app)
            try:
                statuses.append(other.post(self.base+"/business-review/retry",headers=self.headers["review"],json=payload).status_code)
                statuses.append(other.post(self.base+"/business-review/dispose",headers=self.headers["review"],json={
                    **payload,"revision":before["revision"]+1,"finding_id":"A01","decision":"pass","evidence_refs":["D1.amount"]}).status_code)
                statuses.append(other.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"运行中不能完成"}).status_code)
            finally:other.close()
            return await run_graph(snapshot,**kwargs)
        with patch("app.routers.business_review.run_review",side_effect=execute_without_lifespan) as graph:
            response=self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=payload)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(statuses,[409,409,409])
        self.assertEqual(graph.call_count,1)

    def test_late_worker_cannot_publish_over_a_newer_revision(self):
        before=self.start()
        async def execute(snapshot,**kwargs):
            with self.sessions() as db:
                row=db.get(BusinessReviewRun,before["id"])
                row.revision+=1
                db.commit()
            return await run_graph(snapshot,**kwargs)
        with patch("app.routers.business_review.run_review",side_effect=execute):
            response=self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=self.retry_payload(before))
        self.assertEqual(response.status_code,409,response.text)
        current=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertEqual(current["revision"],before["revision"]+2)
        self.assertEqual(current["report"],before["report"])

    def test_old_input_completion_does_not_end_a_newer_material_run(self):
        from app.business_review.service import make_snapshot
        before=self.start()
        async def execute(snapshot,**kwargs):
            with self.sessions() as db:
                task=db.query(models.ReviewTask).one()
                doc=next(d for d in task.documents if d.doc_code=="PI1")
                doc.fields={**doc.fields,"amount":"500000.00"}
                db.commit()
                newer=make_snapshot(db,task)
                self.assertNotEqual(newer.digest,snapshot.digest)
                db.add(BusinessReviewRun(id="newer-material-run",task_id=task.id,input_digest=newer.digest,
                    created_by=db.query(models.User).filter_by(username="review").one().id,
                    snapshot=newer.model_dump(mode="json"),status="running"))
                task.status=models.TaskStatus.AI_REVIEWING;db.commit()
            return await run_graph(snapshot,**kwargs)
        with patch("app.routers.business_review.run_review",side_effect=execute):
            response=self.client.post(self.base+"/business-review/retry",headers=self.headers["review"],json=self.retry_payload(before))
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()["stale"])
        current=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertEqual(current["id"],"newer-material-run")
        self.assertEqual(current["status"],"running")
        self.assertIsNone(current["report"])
        with self.sessions() as db:self.assertEqual(db.query(models.ReviewTask).one().status,models.TaskStatus.AI_REVIEWING)

    def test_process_exit_recovers_persisted_rules_without_rerunning_them(self):
        # Add a real server-owned test receipt fact so a semantic node executes.
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code="PI1").one()
            value="人民币肆拾肆万零伍佰玖拾叁元肆角陆分"
            doc.fields={**doc.fields,"amount_in_words":value}
            receipt=self.receipts/(doc.fields["_parsing"]["run_id"]+".json")
            data=json.loads(receipt.read_text(encoding="utf-8"))
            data["result"]["documents"][0]["fields"].append(dict(key="amount_in_words",value=value,
                status="accepted",confidence=.99,source={"page":1,"quote":value}))
            receipt.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8");db.commit()
        # Copy only this test's temporary DB into a subprocess-readable file.
        with self.engine.connect() as connection,sqlite3.connect(self.root/"business.sqlite") as target:
            connection.connection.driver_connection.backup(target)
        target.close()
        self.engine.dispose()
        self.engine=create_engine(f"sqlite:///{(self.root/'business.sqlite').as_posix()}",connect_args={"check_same_thread":False})
        self.sessions=sessionmaker(bind=self.engine,expire_on_commit=False)
        crashed=subprocess.run([sys.executable,str(Path(__file__).with_name("business_review_crash_worker.py")),str(self.root)],
            capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=45,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
            env={**os.environ,"OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1"})
        self.assertEqual(crashed.returncode,73,crashed.stderr[-2000:])
        running=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertEqual(running["status"],"running");self.assertIsNone(running["report"])
        payload={"input_digest":running["input_digest"],"revision":running["revision"],"reason":"服务进程被中断后核对当前材料并恢复审核","mode":"resume"}
        with patch("app.business_review.graph.evaluate",side_effect=AssertionError("Completed rules must not run again")):
            restored=self.client.post(self.base+"/business-review/recover",headers=self.headers["review"],json=payload)
        self.assertEqual(restored.status_code,200,restored.text)
        result=restored.json();self.assertEqual(result["revision"],running["revision"])
        self.assertEqual(result["status"],"completed")
        self.assertEqual(next(f for f in result["report"]["findings"] if f["id"]=="B01")["status"],"fail")
        self.assertEqual((self.root/"strong-calls.txt").read_text().splitlines(),["strong"])
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"仍有差异，不能归档"}).status_code,409)
        audit=self.client.get(self.base+"/business-review/audit",headers=self.headers["review"]).json()
        recovery=next(a for a in audit if a["kind"]=="recovery_requested")
        self.assertEqual(recovery["reason"],payload["reason"])
        self.assertEqual(recovery["data"]["mode"],"resume")

    def test_recovery_cannot_take_over_a_live_executor(self):
        statuses=[]
        async def execute(snapshot,**kwargs):
            other=TestClient(app)
            try:
                running=other.get(self.base+"/business-review",headers=self.headers["review"]).json()
                statuses.append(other.post(self.base+"/business-review/recover",headers=self.headers["review"],json={
                    "input_digest":running["input_digest"],"revision":running["revision"],
                    "reason":"检查仍在运行的审核不能被第二个请求接管"}).status_code)
            finally:other.close()
            return await run_graph(snapshot,**kwargs)
        with patch("app.routers.business_review.run_review",side_effect=execute):self.start()
        self.assertEqual(statuses,[409])
        with self.sessions() as db:self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind="recovery_requested").count(),0)

    def test_changed_implementation_requires_explicit_full_restart_with_archive(self):
        before=self.start()
        with self.sessions() as db:
            row=db.get(BusinessReviewRun,before["id"]);row.status="running"
            db.query(models.ReviewTask).one().status=models.TaskStatus.AI_REVIEWING
            started=db.query(BusinessReviewAudit).filter_by(run_id=row.id,kind="run_started").one()
            started.data={**started.data,"implementation":"previous-implementation"};db.commit()
        payload={**self.retry_payload(before),"mode":"resume"}
        self.assertEqual(self.client.post(self.base+"/business-review/recover",headers=self.headers["review"],json=payload).status_code,409)
        result=self.client.post(self.base+"/business-review/recover",headers=self.headers["review"],json={**payload,"mode":"restart"})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["revision"],before["revision"]+1)
        audit=self.client.get(self.base+"/business-review/audit",headers=self.headers["review"]).json()
        recovery=next(a for a in audit if a["kind"]=="recovery_requested")
        self.assertEqual(recovery["data"]["previous_report"],before["report"])

    def test_recovery_rejects_roles_stale_versions_and_unregistered_legacy_workers(self):
        before=self.start();payload=self.retry_payload(before)
        for who in ("owner","other"):
            self.assertEqual(self.client.post(self.base+"/business-review/recover",headers=self.headers[who],json=payload).status_code,403)
        self.assertEqual(self.client.post(self.base+"/business-review/recover",headers=self.headers["review"],json=payload).status_code,409)
        with self.sessions() as db:
            db.get(BusinessReviewRun,before["id"]).status="running"
            db.query(models.ReviewTask).one().status=models.TaskStatus.AI_REVIEWING
            db.query(BusinessReviewAudit).filter_by(kind="run_started").delete();db.commit()
        for update in ({"input_digest":"stale"},{"revision":99},{"mode":"resume"},{"mode":"restart"}):
            self.assertEqual(self.client.post(self.base+"/business-review/recover",headers=self.headers["review"],json={**payload,**update}).status_code,409)
        self.assertEqual(self.client.post(self.base+"/business-review/recover",headers=self.headers["review"],json={**payload,"reason":" "*20}).status_code,422)

    def test_legacy_mutations_cannot_change_archived_tasks_or_other_owners_fields(self):
        before=self.start()
        with self.sessions() as db:
            doc=db.query(models.Document).filter_by(doc_code="PI1").one();doc_id=doc.id
        update={"updates":[{"field_key":"amount","value":"12000000.00"}]}
        response=self.client.patch(self.base+f"/documents/{doc_id}/fields",headers=self.headers["other"],json=update)
        self.assertEqual(response.status_code,403,response.text)
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one();task.status=models.TaskStatus.COMPLETED;db.commit()
        for endpoint,payload in [("/return",{"comment":"不能从旧入口退回已归档任务"}),("/run",None),
                                 ("/ai/start",None),("/ai/resolve",{"pending_id":"B01","kind":"accept","comment":"归档后不得更改意见"})]:
            with self.subTest(endpoint=endpoint):
                r=self.client.post(self.base+endpoint,headers=self.headers["review"],json=payload)
                self.assertEqual(r.status_code,409,r.text)
        response=self.client.patch(self.base+f"/documents/{doc_id}/fields",headers=self.headers["review"],json=update)
        self.assertEqual(response.status_code,409,response.text)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).one().status,models.TaskStatus.COMPLETED)
            self.assertEqual(db.query(models.Document).filter_by(doc_code="PI1").one().fields["amount"],"440593.46")
            self.assertEqual(db.get(BusinessReviewRun,before["id"]).report,before["report"])

    def test_completion_requires_recheck_state_even_when_report_is_ready(self):
        before=self.start()
        # Trusted synthetic report isolates the task-state gate from rule quality.
        with self.sessions() as db:
            row=db.get(BusinessReviewRun,before["id"])
            report=json.loads(json.dumps(row.report));report["ready_to_complete"]=True
            for finding in report["findings"]:finding["status"]="pass"
            report["counts"]={"pass":len(report["findings"]),"fail":0,"pending":0,"not_applicable":0}
            row.report=report
            task=db.query(models.ReviewTask).one();task.status=models.TaskStatus.NEED_SUPPLEMENT;db.commit()
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"等待补件不能完成"}).status_code,409)
        with self.sessions() as db:
            task=db.query(models.ReviewTask).one();task.status=models.TaskStatus.TO_RECHECK;db.commit()
        r=self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"受控测试中的当前版本复核完成"})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["status"],"completed")
        self.assertEqual(self.client.post(self.base+"/complete",headers=self.headers["review"],json={"comment":"不能重复归档"}).status_code,409)
        with self.sessions() as db:self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind="completion").count(),1)

    def incoming_document(self, amount="12000000.00"):
        pdf=self.uploads/(uuid.uuid4().hex+".pdf");pdf.write_bytes(b"%PDF-1.4 new payment "+uuid.uuid4().hex.encode())
        run_id=uuid.uuid4().hex
        with self.sessions() as db:owner_id=db.query(models.User).filter_by(username="owner").one().id
        fields={"amount":amount,"currency":"CNY"}
        original=dict(doc_code="PAYMENT_INSTRUCTION-01",type_code="PAYMENT_INSTRUCTION",pdf_file="uploads/"+pdf.name,
            source_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),schema_version="test-receipt",
            fields=[dict(key=k,label=k,value=v,status="accepted",confidence=.99,required=False,data_type="text",
                         source={"page":1,"quote":str(v)}) for k,v in fields.items()])
        (self.receipts/(run_id+".json")).write_text(json.dumps(dict(id=run_id,owner_id=owner_id,state="completed",result={"documents":[original]})),encoding="utf-8")
        return dict(doc_code=original["doc_code"],type_code=original["type_code"],pdf_file=original["pdf_file"],
                    parse_run_id=run_id,fields=fields,replaces_doc_code="PI1")

    def returned_task_digest(self):
        r=self.client.post(self.base+"/return",headers=self.headers["review"],json={"comment":"请补充真实支付指令并核对金额"})
        self.assertEqual(r.status_code,200,r.text)
        return self.client.get(self.base+"/business-review",headers=self.headers["owner"]).json()["current_input_digest"]

    def test_real_supplement_replaces_file_keeps_history_and_invalidates_old_report(self):
        old=self.start();digest=self.returned_task_digest()
        document=self.incoming_document()
        payload={"input_digest":digest,"note":"补充新的支付指令原件并重新核对金额","documents":[document]}
        r=self.client.post(self.base+"/supplement",headers=self.headers["owner"],json=payload)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["status"],"pending");self.assertTrue(r.json()["needs_recheck"])
        current=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertTrue(current["stale"])
        self.assertNotEqual(current["current_input_digest"],digest)
        new=self.start();self.assertNotEqual(new["id"],old["id"])
        self.assertEqual(next(f for f in new["report"]["findings"] if f["rule_id"]=="B01")["status"],"pass")
        self.assertEqual(next(f for f in old["report"]["findings"] if f["rule_id"]=="B01")["status"],"fail")
        with self.sessions() as db:
            audit=db.query(BusinessReviewAudit).filter_by(kind="supplement").one()
            prior=next(d for d in audit.data["previous_snapshot"]["documents"] if d["doc_code"]=="PI1")
            self.assertEqual(prior["sources"]["amount"]["file"],"uploads/PI1.pdf")
            previous=audit.data['changes'][0]['previous_document']
            self.assertEqual(previous['doc_code'],'PI1')
            self.assertEqual(previous['pdf_file'],'uploads/PI1.pdf')
            self.assertEqual(previous['fields']['amount'],'440593.46')
            updated=db.query(models.Document).filter_by(doc_code="PI1").one()
            self.assertEqual(updated.fields["_parsing"]["source_doc_code"],document["doc_code"])
        self.assertEqual(self.client.post(self.base+"/supplement",headers=self.headers["owner"],json=payload).status_code,409)

    def test_supplement_rejects_other_owners_filename_only_and_invalid_receipts_atomically(self):
        digest=self.returned_task_digest();doc=self.incoming_document()
        payload={"input_digest":digest,"note":"本次补充支付指令原件供审核人员复核","documents":[doc]}
        for who in ["other","review"]:
            self.assertEqual(self.client.post(self.base+"/supplement",headers=self.headers[who],json=payload).status_code,403)
        for invalid in [{**payload,"added_files":["pretend.pdf"]},
                        {**payload,"documents":[{**doc,"parse_run_id":None}]},
                        {**payload,"documents":[{**doc,"replaces_doc_code":"MISSING"}]},
                        {**payload,"documents":[doc,doc]}]:
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.post(self.base+"/supplement",headers=self.headers["owner"],json=invalid).status_code,422)
        with self.sessions() as db:
            self.assertEqual(db.query(BusinessReviewAudit).filter_by(kind="supplement").count(),0)
            self.assertEqual(db.query(models.ReviewTask).one().status,models.TaskStatus.NEED_SUPPLEMENT)

    def test_note_only_supplement_still_requires_a_new_review_version(self):
        self.start();digest=self.returned_task_digest()
        payload={"input_digest":digest,"note":"经核对原件仍需审核人员重新解释适用条款"}
        r=self.client.post(self.base+"/supplement",headers=self.headers["owner"],json=payload)
        self.assertEqual(r.status_code,200,r.text)
        current=self.client.get(self.base+"/business-review",headers=self.headers["review"]).json()
        self.assertTrue(current["stale"]);self.assertNotEqual(current["current_input_digest"],digest)


if __name__=="__main__":unittest.main()
