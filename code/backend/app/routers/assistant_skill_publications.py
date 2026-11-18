"""Skill-specific approval endpoints using the existing JWT roles."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..assistant_skill_publications import (
    SkillPublication, SkillPublicationIn, SkillPublicationReviewIn, serialize, submit, review,
)
from ..database import get_db
from ..security import get_current_user, require_role

router = APIRouter(dependencies=[Depends(require_role(models.Role.OPERATOR, models.Role.REVIEWER))])


@router.get('/skill-publications')
def publications(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    query = select(SkillPublication).order_by(SkillPublication.created_at.desc(), SkillPublication.id)
    checker = user.role == models.Role.REVIEWER
    if not checker:
        query = query.where(SkillPublication.owner_id == user.id)
    rows = db.scalars(query).all()
    items = [serialize(row, user) for row in rows]
    return dict(items=items, can_review=checker,
        pending_count=sum(item['can_review'] if checker else item['status'] == 'pending' for item in items))


@router.post('/skill-library/custom/{skill_id}/publication', status_code=201)
def submit_publication(skill_id: str, payload: SkillPublicationIn,
                       db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return serialize(submit(db, user, skill_id, payload.expected_revision), user)


@router.post('/skill-publications/{publication_id}/review',
             dependencies=[Depends(require_role(models.Role.REVIEWER))])
def review_publication(publication_id: str, payload: SkillPublicationReviewIn,
                       db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return serialize(review(db, user, publication_id, payload), user)
