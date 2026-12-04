"""Rule-set management; all changes keep business execution explicit."""
from fastapi import APIRouter, Depends
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Role, User
from ..security import get_current_user
from ..rule_management import rule_sets, service
from ..rule_management.schemas import RuleSetCreate, Team9Import
from .rule_management import translate

router=APIRouter(prefix='/api/settings/rule-sets',tags=['rule-sets'])


@router.get('')
def listing(db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    return {'items':rule_sets.list_rule_sets(db),'can_edit':user.is_active and user.role in {Role.OPERATOR,Role.REVIEWER}}


@router.post('',status_code=201)
def create(payload:RuleSetCreate,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    try:
        result=rule_sets.create_rule_set(db,payload,user);db.commit();return result
    except IntegrityError as exc:
        db.rollback();raise translate(service.VersionConflict('规则集编号已存在')) from exc
    except (service.VersionConflict,LookupError,PermissionError,ValueError) as exc:
        db.rollback();raise translate(exc) from exc


@router.post('/import-team9')
def import_team9(payload:Team9Import,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    try:
        result=rule_sets.import_team9(db,user,payload.rule_set_id);db.commit();return result
    except IntegrityError as exc:
        db.rollback();raise translate(service.VersionConflict('导入发生并发变化，请重新读取')) from exc
    except (service.VersionConflict,LookupError,PermissionError,ValueError) as exc:
        db.rollback();raise translate(exc) from exc


@router.get('/{rule_set_id}')
def detail(rule_set_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    try:return rule_sets.get_rule_set(db,rule_set_id)
    except LookupError as exc:raise translate(exc) from exc
