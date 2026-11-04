"""Register router explicitly in main; all endpoints use existing authentication."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import User, Role
from ..security import get_current_user, require_role
from ..glossary import service
from ..glossary.schemas import EditEntry

router = APIRouter(prefix='/api/glossary', tags=['glossary'])


@router.get('')
def entries(q: str = Query('', max_length=200), db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    return {'contract_version': 'glossary-v1', 'can_edit': user.role == Role.REVIEWER,
            'terms': service.list_entries(db, q)}


@router.get('/{entry_id}')
def entry(entry_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return service.serialize(service.get_entry(db, entry_id))


@router.get('/{entry_id}/history')
def revisions(entry_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return service.history(db, entry_id)


@router.put('/{entry_id}')
def edit(entry_id: str, payload: EditEntry, db: Session = Depends(get_db),
         user: User = Depends(require_role(Role.REVIEWER))):
    return service.edit_entry(db, entry_id, payload, user)
