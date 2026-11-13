"""One shared, persistent choice for future business reviews only."""
import datetime as dt
from sqlalchemy import DateTime, ForeignKey, String, inspect
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base

DEFAULT_MODEL = 'deepseek-v4.1-flash'
MODELS = [
    {'id': DEFAULT_MODEL, 'label': 'DeepSeek V4.1 Flash'},
    {'id': 'glm-5.3', 'label': 'GLM 5.3'},
    {'id': 'qwen3.8-flash', 'label': '千问 3.8 Flash'},
]


class ReviewModelSetting(Base):
    __tablename__ = 'review_model_settings'
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    model: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True),
        default=lambda: dt.datetime.now(dt.timezone.utc))


def selected_model(db):
    # Older installations retain their original model until explicit migration.
    if not inspect(db.connection()).has_table(ReviewModelSetting.__tablename__):
        return DEFAULT_MODEL
    row = db.get(ReviewModelSetting, 'business_review')
    return row.model if row else DEFAULT_MODEL


def save_model(db, model, actor):
    if model not in {item['id'] for item in MODELS}:
        raise ValueError('请选择列表中的审核模型')
    row = db.get(ReviewModelSetting, 'business_review')
    if row is None:
        row = ReviewModelSetting(key='business_review', model=model)
        db.add(row)
    row.model, row.actor_id = model, actor.id
    row.updated_at = dt.datetime.now(dt.timezone.utc)
    db.flush()
    return model
