from types import SimpleNamespace
from app.business_review.history import compare_runs

def row(fid, subject, status='pass'):
    return {'finding_id':fid,'rule_id':'same','subject_id':subject,'status':status,'reason':'text','risk_level':'low'}
def run(i,rows): return SimpleNamespace(id=i,findings=rows)

def test_subjects_are_independent():
    x=compare_runs(run(1,[row('one','s1'),row('two','s2')]),run(2,[row('one','s1','fail'),row('two','s2')]))
    assert len(x['changes'])==1 and x['changes'][0]['subject_id']=='s1'
    assert x['changes'][0]['fields']['status']=={'before':'pass','after':'fail'}
    assert '原件快照' in x['scope']

def test_duplicate_identities_do_not_create_false_additions():
    x=compare_runs(run(1,[row('one','s1'),row('one','s1')]),run(2,[row('one','s1'),row('new','s2')]))
    assert x['unmatched_before']==2 and not x['changes']

def test_added_and_removed_are_recorded_when_identities_valid():
    x=compare_runs(run(1,[row('one','s1')]),run(2,[row('two','s2')]))
    assert {item['kind'] for item in x['changes']}=={'added','removed'}

def test_task_authorization_precedes_history_query(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from app.routers import review_history
    monkeypatch.setattr(review_history,'_get_task',lambda *a:object())
    def denied(*args): raise HTTPException(403,'denied')
    monkeypatch.setattr(review_history,'_require_task_read',denied)
    class DB:
        def query(self,*args): raise AssertionError('query before authorization')
    with pytest.raises(HTTPException) as exc: review_history.history('case',DB(),object())
    assert exc.value.status_code==403

def test_unknown_or_other_task_run_not_readable(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from app.routers import review_history
    monkeypatch.setattr(review_history,'_get_task',lambda *a:SimpleNamespace(id=1))
    monkeypatch.setattr(review_history,'_require_task_read',lambda *a:None)
    class Query:
        def filter(self,*args):return self
        def all(self):return [run(1,[])]
    class DB:
        def query(self,*args):return Query()
    with pytest.raises(HTTPException) as exc: review_history.compare('case',1,99,DB(),object())
    assert exc.value.status_code==404
