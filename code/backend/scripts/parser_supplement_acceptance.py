"""Actual response replay through replacement APIs, without fresh inference.

Re-upload the same originals to test version/reset behavior. This does not claim
that a borrower supplied corrected material or that corrected wording was read.
Caller supplies a temporary database, upload root and receipt store.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import uuid

from app import models
from app.business_review.storage import BusinessReviewAudit
from app.parsing.jobs import save_completed


def accept_supplement(client,sessions,uploads,docs,owner,headers,review_headers):
    def copy_documents(originals):
        batch=uuid.uuid4().hex;folder=uploads/batch;folder.mkdir()
        (folder/'.owner.json').write_text(json.dumps({'owner_id':owner}),encoding='utf-8')
        copies=deepcopy(originals)
        for index,doc in enumerate(copies,1):
            source=uploads.joinpath(*Path(doc['pdf_file']).parts[1:])
            target=folder/f'{index}.pdf';shutil.copyfile(source,target)
            assert hashlib.sha256(target.read_bytes()).hexdigest()==doc['source_sha256']
            doc['pdf_file']=f'uploads/{batch}/{index}.pdf'
        return copies

    def inputs(documents,run_id):
        return [dict(doc_code=d['doc_code'],type_code=d['type_code'],pdf_file=d['pdf_file'],parse_run_id=run_id,
            fields={f['key']:f['value'] for f in d['fields']}) for d in documents]

    # Separate paths ensure the baseline task cannot authorize these old files.
    initial=copy_documents(docs);receipt=save_completed({'documents':initial},owner)
    documents=inputs(initial,receipt['parse_run_id'])
    context_response=client.post('/api/parsing/facility-context',headers=headers,json={'documents':documents})
    assert context_response.status_code==200,context_response.text
    context=context_response.json()
    allocation=next(a for a in context['allocations'] if a['status']=='accepted' and len(a['borrower_ids'])==1)
    selection=dict(borrower_id=allocation['borrower_ids'][0],allocation_id=allocation['id'],
        reason='仅为隔离接口验收：记录旧关联，验证重新提交原件后的留痕及失效；不认定实际业务已通过')
    dd_input=next(d for d in documents if d['type_code']=='DRAWDOWN_INSTRUCTION')
    old_reason='仅为隔离测试：对照同一原件复述已识别金额，用于验证旧确认不会自动沿用'
    dd_input['field_confirmations']={'amount':old_reason}
    response=client.post('/api/tasks',headers=headers,json=dict(borrower='隔离补件验收（实际主体仍未决）',
        drawdown_currency='CNY',drawdown_amount='12000000.00',documents=documents,facility_selection=selection))
    assert response.status_code==201,response.text
    base='/api/tasks/'+response.json()['task_code']
    get_detail=lambda:client.get(base,headers=headers).json()
    old=get_detail()
    old_dd=next(d for d in old['documents'] if d['type_code']=='DRAWDOWN_INSTRUCTION')
    old_audit=old_dd['fields']['_parsing']['fields']['amount']
    assert old_audit['status']=='confirmed' and old_audit['confirmation_reason']==old_reason
    old_paths=[];digests=[]
    for kind in ('DRAWDOWN_INSTRUCTION','FACILITY_LETTER'):
        before=get_detail();target=next(d for d in before['documents'] if d['type_code']==kind)
        old_paths.append(target['pdf_file'])
        assert client.post(base+'/return',headers=review_headers,json={'comment':'隔离测试：请重新提交原件并重新核对识别结果'}).status_code==200
        current=client.get(base+'/business-review',headers=headers).json()['current_input_digest'];digests.append(current)
        original=next(d for d in initial if d['type_code']==kind)
        new_doc=copy_documents([original])[0]
        new_receipt=save_completed({'documents':[new_doc]},owner)
        incoming=inputs([new_doc],new_receipt['parse_run_id'])[0]
        incoming['replaces_doc_code']=target['doc_code']
        payload=dict(input_digest=current,note='隔离接口测试：同一原件重新上传并绑定新解析回执，要求重新审核',documents=[incoming])
        response=client.post(base+'/supplement',headers=headers,json=payload)
        assert response.status_code==200,response.text
        assert response.json()['status']=='pending' and response.json()['needs_recheck']
        after=get_detail();updated=next(d for d in after['documents'] if d['type_code']==kind)
        assert len(after['documents'])==7 and updated['id']==target['id'] and updated['doc_code']==target['doc_code']
        meta=updated['fields']['_parsing']
        assert meta['run_id']==new_receipt['parse_run_id'] and updated['pdf_file']==new_doc['pdf_file']
        assert meta['source_sha256']==original['source_sha256']
        assert all(a.get('confirmed_by') is None and not a.get('confirmation_reason') for a in meta['fields'].values())
        if kind=='DRAWDOWN_INSTRUCTION':
            assert updated['fields']['amount']=='12000000.00' and updated['fields']['borrower'] is None
            assert meta['fields']['amount']['status']=='accepted'
        else:
            assert not meta.get('facility_context')
            assert updated['fields']['facility_terms'] is None and 'facility_terms' in meta['unresolved_fields']
        assert after['result_counts']=={'pass':0,'fail':0,'warn':0}
        new_digest=client.get(base+'/business-review',headers=headers).json()['current_input_digest']
        assert current!=new_digest
        with sessions() as db:
            audits=db.query(BusinessReviewAudit).filter_by(kind='supplement').order_by(BusinessReviewAudit.created_at).all()
            audit=audits[-1]
            previous=audit.data['changes'][0]['previous_document']
            assert previous['fields']==target['fields'] and previous['field_sources']==target['field_sources']
            if kind=='DRAWDOWN_INSTRUCTION':
                assert previous['fields']['_parsing']['fields']['amount']['confirmation_reason']==old_reason
            else:assert previous['fields']['_parsing']['facility_context']['selection']==selection
        assert client.post(base+'/supplement',headers=headers,json=payload).status_code==409
        for path in (target['pdf_file'],updated['pdf_file']):
            assert client.get('/'+path).status_code==401
            assert client.get('/'+path,headers=headers).status_code==200
            assert client.get('/'+path,headers=review_headers).status_code==200
        assert client.post(base+'/complete',headers=review_headers,json={'comment':'未决材料不能归档'}).status_code==409
        rerun=client.post(base+'/run',headers=review_headers)
        assert rerun.status_code==200,rerun.text
        assert [r['rule_id'] for r in rerun.json()['results']]==['PARSING_READY']
    assert len(set(digests))==2
    # Old metadata and files survive both replacements; current fields stay new.
    with sessions() as db:
        task=db.query(models.ReviewTask).filter_by(task_code=base.rsplit('/',1)[1]).one()
        assert db.query(BusinessReviewAudit).filter_by(task_id=task.id,kind='supplement').count()==2
    return dict(scope='传入材料原件重复上传及真实响应重放；非补正内容识别、非浏览器、无新模型调用',task_code=base.rsplit('/',1)[1],
        replacements=2,stable_document_ids=True,new_receipts_bound=True,old_confirmations_not_inherited=True,
        old_fields_and_confirmation_audits_preserved=True,old_facility_selection_not_inherited_after_fol_replacement=True,
        old_and_current_originals_authorized=True,stale_submission_rejected=True,material_digests_changed=True,
        old_rule_results_cleared=True,unresolved_fields_preserved=True,rerun_returns_parsing_ready=True,completion_blocked=True)
