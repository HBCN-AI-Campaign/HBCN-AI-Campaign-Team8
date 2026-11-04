"""Explicit additive glossary migration/import. Never executed by request or import."""
import json
from pathlib import Path
from sqlalchemy import text
from ..config import settings
from ..database import engine, Base
from .models import GlossaryEntry, GlossaryRevision


def load_research():
    return json.loads(Path(__file__).with_name('research-v1.json').read_text(encoding='utf-8'))


def migrate(bind=engine):
    research = load_research()
    with bind.begin() as conn:
        if bind.dialect.name == 'postgresql':
            if conn.scalar(text('SELECT current_schema()')) != settings.BUSINESS_DATABASE_SCHEMA:
                raise RuntimeError('Business schema differs; glossary migration refused')
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('hbcn_business_migration'))"))
        elif not (bind.dialect.name == 'sqlite' and settings.BUSINESS_EXECUTION_MODE == 'isolated_test'):
            raise RuntimeError('Use configured business PostgreSQL or isolated test')
        Base.metadata.create_all(conn, tables=[GlossaryEntry.__table__, GlossaryRevision.__table__])
        existing = set(conn.execute(GlossaryEntry.__table__.select()).scalars())
        for entry in research['terms']:
            if entry['id'] in existing:
                continue
            content = {k: v for k, v in entry.items() if k != 'id'}
            conn.execute(GlossaryEntry.__table__.insert().values(id=entry['id'], revision=1, content=content))
            conn.execute(GlossaryRevision.__table__.insert().values(entry_id=entry['id'], revision=1,
                before=None, after=content, actor_name='研究资料导入 2026-11-02 v1', reason='初始来源记录'))


if __name__ == '__main__':
    migrate()
