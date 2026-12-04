from types import SimpleNamespace as NS
import pytest
from fastapi import HTTPException
from app import models, workbench_mail_service as mail
from app.business_review import service, rule_settings
from app.execution.service import _restore_failed_checker_recheck

def task(kind='guarantee_personal', status=models.TaskStatus.TO_RECHECK):
    return NS(association_data={'_review_config': {'rule_set_id':kind}}, status=status, assigned_reviewer_id=7)
def actor(id=7, role=models.Role.REVIEWER): return NS(id=id, role=role)

def test_scope():
    assert mail.guarantee_checker_allowed(task(),actor())
    assert not mail.guarantee_checker_allowed(task(),actor(8))
    assert not mail.guarantee_checker_allowed(task(status=models.TaskStatus.PENDING),actor())
    assert not mail.guarantee_checker_allowed(task(),actor(7,models.Role.OPERATOR))
    assert mail.guarantee_checker_allowed(task('disbursement'),actor(8))

def test_mail_enforces_scope(monkeypatch):
    monkeypatch.setattr(mail,'mutable_task',lambda db,t:t)
    with pytest.raises(HTTPException) as e: mail.review_mail(None,task(),actor(8),NS())
    assert e.value.status_code==403
    def stop(*a): raise RuntimeError('version validation')
    monkeypatch.setattr(mail,'_assert_expected',stop)
    with pytest.raises(RuntimeError,match='version validation'):
        mail.review_mail(None,task(),actor(),NS(expected_version_id=1,expected_review_run_id=2))

def test_archive_enforces_scope_without_changing_loan(monkeypatch):
    monkeypatch.setattr(service,'_lock_current_run',lambda db,t,run:run)
    with pytest.raises(ValueError,match='指定复核人'):
        service.archive_review_task(None,task(),object(),actor=actor(8),comment='')
    def stop(*a): raise RuntimeError('rule validation')
    monkeypatch.setattr(rule_settings,'current_configuration_findings',stop)
    with pytest.raises(RuntimeError,match='rule validation'):
        service.archive_review_task(None,task('disbursement'),NS(findings=[]),actor=actor(8),comment='')

@pytest.mark.parametrize(('changes','expected'), [
    ({}, True),
    ({'assigned_reviewer_id': 8}, False),
    ({'status': models.TaskStatus.PENDING}, False),
    ({'association_data': {'_review_config': {'rule_set_id': 'disbursement'}}}, False),
])
def test_failed_checker_recheck_restores_only_eligible_guarantee_task(changes, expected):
    item = task(status=models.TaskStatus.AI_REVIEWING)
    for key, value in changes.items(): setattr(item, key, value)
    payload = {'checker_recheck': True, 'actor_id': 7}
    assert _restore_failed_checker_recheck(item, payload) is expected
    assert item.status == (models.TaskStatus.TO_RECHECK if expected else changes.get('status', models.TaskStatus.AI_REVIEWING))

def test_failed_non_checker_review_does_not_restore():
    item = task(status=models.TaskStatus.AI_REVIEWING)
    assert not _restore_failed_checker_recheck(item, {'checker_recheck': False, 'actor_id': 7})
    assert item.status == models.TaskStatus.AI_REVIEWING
