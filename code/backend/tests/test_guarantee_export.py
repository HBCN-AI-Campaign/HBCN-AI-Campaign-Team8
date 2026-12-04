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
