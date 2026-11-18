"""Standalone router; application registration is owned by the main integrator."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Role, User
from ..security import get_current_user, require_role
from ..rule_management import service
from ..rule_management.catalog import field_catalog
from ..rule_management.schemas import RuleEdit

router = APIRouter(prefix="/api/settings/rules", tags=["rule-settings"])


@router.delete("/{rule_id}")
def delete(rule_id: str, expected_version: int = Query(ge=1),
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        row = service.delete_rule(db, rule_id, expected_version, "从规则维护删除", user)
        db.commit()
        return {"deleted": True, "rule_id": rule_id, "version": row["version"]}
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "规则版本并发冲突，请刷新目录") from exc
    except (service.CatalogUnavailable, service.VersionConflict, LookupError, PermissionError, ValueError) as exc:
        db.rollback()
        raise translate(exc) from exc


def translate(exc):
    if isinstance(exc, service.CatalogUnavailable):
        return HTTPException(503, detail=str(exc))
    if isinstance(exc, service.VersionConflict):
        return HTTPException(409, detail=str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(404, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(403, detail=str(exc))
    return HTTPException(422, detail=str(exc))


@router.get("")
def rules(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        rows = service.list_rules(db)
    except service.CatalogUnavailable as exc:
        raise translate(exc) from exc
    return dict(items=rows, count=len(rows), group_count=len({row["rule_no"] for row in rows}),
                can_edit=user.is_active and user.role in {Role.REVIEWER, Role.OPERATOR}, save_reexecutes_tasks=False)


@router.get("/fields")
def fields(user: User = Depends(get_current_user)):
    return {"items": field_catalog()}


@router.get("/{rule_id}/versions")
def versions(rule_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        return {"items": service.history(db, rule_id)}
    except (service.CatalogUnavailable, LookupError) as exc:
        raise translate(exc) from exc


@router.get("/{rule_id}/versions/{version}")
def version(rule_id: str, version: int, db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    try:
        return service.get_revision(db, rule_id, version)
    except (service.CatalogUnavailable, LookupError) as exc:
        raise translate(exc) from exc


@router.get("/{rule_id}")
def rule(rule_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        return service.get_revision(db, rule_id)
    except (service.CatalogUnavailable, LookupError) as exc:
        raise translate(exc) from exc


@router.post("/{rule_id}/versions", status_code=201)
def save(rule_id: str, payload: RuleEdit, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    try:
        row = service.save_revision(db, rule_id, payload, user)
        db.commit()
        return row
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, detail="规则版本并发冲突，保存未发生；请重新读取") from exc
    except (service.CatalogUnavailable, service.VersionConflict, LookupError, PermissionError, ValueError) as exc:
        db.rollback()
        raise translate(exc) from exc
