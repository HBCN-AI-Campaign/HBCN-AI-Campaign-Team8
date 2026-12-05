from io import BytesIO
from types import SimpleNamespace
from openpyxl import load_workbook
import pytest
from app.guarantee_export import build_guarantee_workbook

def test_saved_subject_findings_remain_separate_and_formula_is_text():
    task=SimpleNamespace(task_code='test')
    run=SimpleNamespace(id=5,input_hash='old',findings=[{'finding_id':'f1','subject_id':'s1','rule_id':'r','status':'fail','reason':'=1+1','rule_revision':{'version':1,'description':'rule'}},{'finding_id':'f2','subject_id':'s2','rule_id':'r','status':'pass','resolution':{'action':'recorded'}}])
    content,meta=build_guarantee_workbook(task,run,'new')
    sheet=load_workbook(BytesIO(content)).active
    assert not meta['is_current'] and '历史审核' in sheet['B3'].value
    assert [sheet['A7'].value,sheet['A8'].value] == ['s1','s2']
    assert sheet['K7'].value == '=1+1' and sheet['K7'].data_type == 's'
    assert 'recorded' in sheet['M8'].value and sheet['H7'].value == 'fail'

def test_missing_run_never_fabricates_results():
    with pytest.raises(ValueError): build_guarantee_workbook(SimpleNamespace(task_code='test'),None,'x')

def test_route_rejects_other_task_and_loan(monkeypatch):
    from fastapi import HTTPException
    from app.routers import supporting_export as route
    monkeypatch.setattr(route, 'task_for_user', lambda *_: None)
    with pytest.raises(HTTPException) as exc: route.export_guarantee_review('x',db=object(),user=object())
    assert exc.value.status_code == 404
    monkeypatch.setattr(route, 'task_for_user', lambda *_: SimpleNamespace(association_data={}))
    with pytest.raises(HTTPException) as exc: route.export_guarantee_review('x',db=object(),user=object())
    assert exc.value.status_code == 422

def test_route_passes_report_operation_dicts_to_guarantee_export(monkeypatch):
    from app.routers import supporting_export as route
    from app.business_review import review_configuration
    task=SimpleNamespace(id=1,task_code='CGT-1',association_data={})
    run=SimpleNamespace(id=69,input_hash='digest',findings=[{'finding_id':'f1','rule_id':'r1','status':'pass'}])
    monkeypatch.setattr(route,'task_for_user',lambda *_:task)
    monkeypatch.setattr(route,'input_digest_for_display',lambda *_:'digest')
    monkeypatch.setattr(route,'latest_review_run',lambda *_:run)
    monkeypatch.setattr(review_configuration,'is_guarantee',lambda _:True)
    monkeypatch.setattr(route,'eager_load_verifications',lambda *_:None)
    from app import report_operations
    monkeypatch.setattr(report_operations,'list_operations',lambda *_:{'records':[{
        'event_id':58,'schema':'report-operations/1','scope':{'finding_ids':['f1']},
        'response_text':'核对后的运营回复','needs_follow_up':True,'follow_up_text':'补充材料后跟进'}]})
    response=route.export_guarantee_review('CGT-1',db=object(),user=object())
    sheet=load_workbook(BytesIO(response.body)).active
    assert sheet['N7'].value=='核对后的运营回复'
    assert sheet['O7'].value=='需要跟进'
    assert sheet['P7'].value=='补充材料后跟进'
