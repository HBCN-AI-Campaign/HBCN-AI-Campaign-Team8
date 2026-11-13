from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import User
from ..security import get_current_user
from ..review_model_settings import MODELS, selected_model, save_model

router = APIRouter(prefix='/api/settings/review-model', tags=['review-model'])


class ModelSelection(BaseModel):
    model: str


@router.get('')
def read(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {'model': selected_model(db), 'models': MODELS}


@router.put('')
def save(payload: ModelSelection, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    try:
        model = save_model(db, payload.model, user)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return {'model': model, 'models': MODELS}
