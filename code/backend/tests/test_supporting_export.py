"""Isolated synthetic records; no parsing/model/cloud/production database calls."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.business_review.service import input_fingerprint
from app.database import Base, get_db
from app.routers.supporting_export import router
from app.security import create_access_token


class SupportingExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.engine=create_engine('sqlite:///'+(Path(self.tmp.name)/'export.db').as_posix(),connect_args={'check_same_thread':False})
        Base.metadata.create_all(self.engine)
        self.factory=sessionmaker(bind=self.engine,expire_on_commit=False)
        with self.factory() as db:
            users=[models.User(username=name,display_name=name,hashed_password='unused',role=role)
                   for name,role in [('owner',models.Role.OPERATOR),('other',models.Role.OPERATOR),('checker',models.Role.REVIEWER)]]
            db.add_all(users);db.flush()
            self.owner=users[0].id
            task=models.ReviewTask(task_code='ISOLATED-EXPORT',borrower='隔离合成样张（非业务材料）',
                drawdown_currency='USD',drawdown_amount=100,submitted_by=self.owner)
            db.add(task);db.flush();self.task_id=task.id
            definitions=[('DD','DRAWDOWN_INSTRUCTION',{'drawdown_date':'2026-11-04','currency':'USD','amount':100}),
                ('PI','PAYMENT_INSTRUCTION',{'payment_date':'2026-11-04','payee':'测试收款人','currency':'USD','amount':'100.00'}),
                ('C1','COMMERCIAL_CONTRACT',{'contract_no':'C-01','date':'2026-10-01','goods_or_service':'测试货物','amount':500,'currency':'USD'}),
                ('O1','COMMERCIAL_ORDER',{'order_no':'O-01','currency':'USD','amount':100,'unit_price':10,'quantity':10,'used_amount':0}),
                ('I1','PROFORMA_INVOICE',{'invoice_no':'INV-01','date':'2026-10-02','currency':'USD','amount':100,
                    'line_items':[{'description':'商品甲','quantity':'4','unit':'件','unit_price':'10','amount':'40'},
                                  {'description':'=HYPERLINK("https://invalid","商品乙")','quantity':'6','unit':'件','unit_price':'10','amount':'60'}]}),
                ('C2','COMMERCIAL_CONTRACT',{'contract_no':'UNASSIGNED','amount':999,'currency':'USD'})]
            docs=[models.Document(task_id=task.id,doc_code=code,type_code=models.DocumentType(kind),fields=fields) for code,kind,fields in definitions]
            db.add_all(docs);db.flush();self.ids={d.doc_code:d.id for d in docs}
            task.documents=docs
            digest=input_fingerprint(task)
            self.digest=digest
            group={'payment_doc_id':self.ids['PI'],'relations':[
                {'from_doc_id':self.ids['PI'],'to_doc_id':self.ids[code],'association_status':'supported','kind':rel}
                for code,rel in [('DD','payment_drawdown'),('C1','payment_contract'),('O1','payment_support'),('I1','payment_support')]]}
            finding={'finding_id':'f1','rule_id':'R1','rule_name':'主体核对','status':'needs_review','reason':'请核实收款主体',
                'dimension':'C','reminder':['补充说明'], 'transaction_scope':{'payment_doc_id':self.ids['PI']}}
            run=models.BusinessReviewRun(task_id=task.id,input_hash=digest,status='needs_review',findings=[finding],
                decision_model={'transaction_groups':{'groups':[group]}})
            db.add(run);db.commit();self.run_id=run.id
        app=FastAPI();app.include_router(router)
        def isolated_db():
            with self.factory() as db:yield db
        app.dependency_overrides[get_db]=isolated_db
        self.client=TestClient(app)
        self.url='/api/tasks/ISOLATED-EXPORT/supporting-materials.xlsx'
        self.headers={name:{'Authorization':'Bearer '+create_access_token(name,role)}
            for name,role in [('owner','operator'),('other','operator'),('checker','reviewer')]}

    def tearDown(self):
        self.client.close();self.engine.dispose();self.tmp.cleanup()

    def workbook(self,headers=None):
        response=self.client.get(self.url,headers=headers or self.headers['owner'])
        self.assertEqual(response.status_code,200,response.text if response.status_code!=200 else '')
        return load_workbook(BytesIO(response.content)),response

    def test_template_columns_independent_goods_rows_no_allocations_or_formula_injection(self):
        workbook,response=self.workbook()
        s=workbook.active
        self.assertEqual([s.cell(2,c).value for c in (21,22,23)],['币种','单价','总额'])
        self.assertEqual(workbook.sheetnames,['支持性材料明细'])
        self.assertTrue(all(s.cell(r,1).value is None for r in range(1,s.max_row+1)))
        self.assertEqual([s.cell(r,9).value for r in range(3,6)],['C-01',None,'UNASSIGNED'])
        self.assertEqual(s['X3'].value,0)
        self.assertIsNone(s['P3'].value)
        self.assertIsNone(s['AG5'].value)
        self.assertEqual([s['AE3'].value,s['AE4'].value],[40,60])
        self.assertEqual(s['AA4'].data_type,'s')
        self.assertEqual(s['D3'].value,100)
        self.assertIsNone(s['D4'].value)
        self.assertEqual(s['B3'].data_type,'d')
        self.assertEqual(s['E3'].value.date().isoformat(),'2026-11-04')
        self.assertEqual(s['AH3'].value,'主体核对：请核实收款主体；补充说明')
        self.assertIsNone(s.cell(4,34).value)
        self.assertEqual(s['B1'].value,'提款日期')
        self.assertEqual(s['AH5'].value,'本材料尚未明确对应支付。')
        self.assertEqual(response.headers['X-Review-Is-Current'],'true')
        if os.environ.get('SUPPORTING_EXPORT_SAMPLE'):
            Path(os.environ['SUPPORTING_EXPORT_SAMPLE']).write_bytes(response.content)

    def test_stale_review_does_not_mix_old_comments_or_associations_with_current_materials(self):
        with self.factory() as db:
            run=db.get(models.BusinessReviewRun,self.run_id);run.input_hash='old-input';db.commit()
        book,response=self.workbook()
        s=book.active
        self.assertEqual(response.headers['X-Review-Is-Current'],'false')
        self.assertIn('未采用历史评论或关联',s['AH3'].value)
        self.assertNotIn('请核实收款主体',s['AH3'].value)
        self.assertTrue(any(s.cell(r,25).value=='INV-01' and s.cell(r,34).value=='本材料尚未明确对应支付。' for r in range(3,s.max_row+1)))

    def test_access_is_owner_or_reviewer_and_download_is_not_a_business_write(self):
        self.assertEqual(self.client.get(self.url).status_code,401)
        self.assertEqual(self.client.get(self.url,headers=self.headers['other']).status_code,404)
        self.workbook(self.headers['checker'])
        with self.factory() as db:
            self.assertEqual(db.query(models.BusinessReviewRun).count(),1)
            self.assertEqual(db.get(models.ReviewTask,self.task_id).status,models.TaskStatus.PENDING)
            self.assertEqual(db.query(models.BusinessReviewEvent).count(),0)

    def test_not_run_exports_current_materials_without_inventing_payment_links(self):
        with self.factory() as db:
            db.query(models.BusinessReviewRun).delete();db.commit()
        s=self.workbook()[0].active
        self.assertIn('尚无审核结果',s['AH3'].value)
        self.assertIsNone(s['I3'].value)
        self.assertTrue(any(s.cell(r,9).value=='C-01' and s.cell(r,34).value=='本材料尚未明确对应支付。' for r in range(3,s.max_row+1)))

    def test_bound_absent_and_masked_fields_do_not_export_retained_old_values(self):
        from app.business_review.verifications import record
        for raw_status in ('absent_in_source', 'masked_in_source'):
            with self.subTest(status=raw_status):
                with self.factory() as db:
                    task=db.get(models.ReviewTask,self.task_id)
                    record(db,task=task,doc_id=self.ids['PI'],field_key='amount',
                        status=models.VerificationStatus(raw_status),
                        source_ref='隔离原件第1页',actor=db.get(models.User,self.owner))
                    db.commit()
                # A second request also exercises the read-digest cache path.
                for _ in range(2):
                    sheet,response=self.workbook()
                    self.assertIsNone(sheet.active['H3'].value)
                    self.assertEqual(response.headers['X-Review-Is-Current'],'false')
                with self.factory() as db:
                    self.assertEqual(db.get(models.Document,self.ids['PI']).fields['amount'],'100.00')
                    self.assertEqual(db.query(models.BusinessReviewRun).count(),1)
        with self.factory() as db:
            self.assertEqual(db.query(models.FieldVerification).count(),2)

    def test_export_uses_explicit_machine_working_value_including_zero(self):
        with self.factory() as db:
            doc=db.get(models.Document,self.ids['PI'])
            doc.fields={**doc.fields,'_parsing':{'fields':{
                'amount':{'machine':{'effective_value':0}},
                'payee':{'machine':{'effective_value':'当前采用的收款人'}}}}}
            db.commit()
        sheet,response=self.workbook()
        self.assertEqual(sheet.active['H3'].value,0)
        self.assertEqual(sheet.active['F3'].value,'当前采用的收款人')
        self.assertEqual(response.headers['X-Review-Is-Current'],'false')

    def test_missing_payment_date_does_not_become_debit_or_application_date(self):
        with self.factory() as db:
            doc=db.get(models.Document,self.ids['PI'])
            doc.fields={**doc.fields,'payment_date':None,'debit_date':'2026-10-12',
                'date':'2026-10-11','application_date':'2026-10-11'}
            db.commit()
        sheet=self.workbook()[0].active
        self.assertIsNone(sheet['E3'].value)
        with self.factory() as db:
            self.assertEqual(db.get(models.Document,self.ids['PI']).fields['debit_date'],'2026-10-12')

    def test_explicit_shared_reference_is_marked_without_summing_or_allocating(self):
        with self.factory() as db:
            task=db.get(models.ReviewTask,self.task_id)
            payment=models.Document(task_id=task.id,doc_code='PI2',type_code=models.DocumentType.PAYMENT_INSTRUCTION,
                fields={'amount':20,'currency':'USD','payee':'另笔测试收款人'})
            db.add(payment);db.flush();db.refresh(task)
            run=db.get(models.BusinessReviewRun,self.run_id)
            group={'payment_doc_id':payment.id,'relations':[{'from_doc_id':payment.id,'to_doc_id':self.ids['I1'],
                'kind':'payment_support','association_status':'uncertain','reason':'共享归属待核实'}]}
            groups=run.decision_model['transaction_groups']['groups']+[group]
            run.decision_model={'transaction_groups':{'groups':groups}}
            run.input_hash=input_fingerprint(task);db.commit()
        s=self.workbook()[0].active
        comments=[s.cell(row,34).value or '' for row in range(3,s.max_row+1)]
        self.assertEqual(sum('共享材料 I1' in comment for comment in comments),2)
        self.assertTrue(any('共享归属待核实' in comment for comment in comments))
        self.assertTrue(any(s.cell(row,33).value is None for row in range(3,s.max_row+1)))
        self.assertFalse(any(cell.data_type=='f' for row in s for cell in row))

    def test_payment_blocks_align_types_and_keep_same_type_documents_isolated(self):
        with self.factory() as db:
            task=db.get(models.ReviewTask,self.task_id)
            contract=models.Document(task_id=task.id,doc_code='C3',type_code=models.DocumentType.COMMERCIAL_CONTRACT,
                fields={'contract_no':'C-03','amount':300,'currency':'USD'})
            payment=models.Document(task_id=task.id,doc_code='PI2',type_code=models.DocumentType.PAYMENT_INSTRUCTION,
                fields={'payment_date':'2026-11-05','amount':20,'currency':'USD','payee':'第二收款人'})
            db.add_all([contract,payment]);db.flush();db.refresh(task)
            run=db.get(models.BusinessReviewRun,self.run_id)
            groups=run.decision_model['transaction_groups']['groups']
            first_group={**groups[0], 'relations':[
                *groups[0]['relations'],
                {'from_doc_id':groups[0]['payment_doc_id'],'to_doc_id':contract.id,
                 'kind':'payment_contract','association_status':'supported'},
            ]}
            run.decision_model={'transaction_groups':{'groups':[
                first_group,
                {'payment_doc_id':payment.id,'relations':[{'from_doc_id':payment.id,'to_doc_id':self.ids['C2'],
                    'kind':'payment_contract','association_status':'supported'}]},
            ]}}
            run.input_hash=input_fingerprint(task)
            db.commit()
        sheet=self.workbook()[0].active
        payment_rows=[r for r in range(3,sheet.max_row+1) if sheet.cell(r,5).value is not None]
        self.assertEqual(len(payment_rows),2)
        first,second=payment_rows
        self.assertEqual(sheet.cell(first,9).value,'C-01')
        self.assertEqual(sheet.cell(first + 1,9).value,'C-03')
        # The second payment owns C2, so it starts its own contract column row.
        self.assertEqual(sheet.cell(second,9).value,'UNASSIGNED')
        self.assertEqual(sheet.cell(first,15).value,500)
        self.assertEqual(sheet.cell(first + 1,15).value,300)
        self.assertEqual(sheet.cell(second,15).value,999)
        self.assertEqual([sheet.cell(r,31).value for r in range(first,second)],[40,60])
        self.assertEqual(sum(sheet.cell(r,31).value or 0 for r in range(first,second)),100)

