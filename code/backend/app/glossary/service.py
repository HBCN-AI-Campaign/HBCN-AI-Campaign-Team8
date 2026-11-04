"""Shared dictionary read/edit; immutable provenance snapshots and CAS revisions."""
import copy
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.exc import IntegrityError
from .models import GlossaryEntry, GlossaryRevision
from .schemas import EditEntry


def get_entry(db, entry_id):
    row = db.get(GlossaryEntry, entry_id)
    if row is None:
        raise HTTPException(404, '词条不存在')
    return row


def serialize(row):
    return {'id': row.id, 'revision': row.revision, **row.content}


def list_entries(db, q=''):
    rows = db.scalars(select(GlossaryEntry).order_by(GlossaryEntry.id)).all()
    needle = q.strip().casefold()
    return [serialize(r) for r in rows if not needle or needle in (
        r.content['term'] + ' ' + ' '.join(r.content.get('aliases', [])) + ' ' +
        r.content.get('scope', '') + ' ' + r.content.get('user_note', '')).casefold()]


def edit_entry(db, entry_id, edit: EditEntry, actor):
    row = get_entry(db, entry_id)
    if row.revision != edit.revision:
        raise HTTPException(409, '词条已更新，请刷新后再保存')
    before = copy.deepcopy(row.content)
    after = {**before, 'user_note': edit.user_note.strip(), 'aliases': edit.aliases}
    # Unchanged content produces no invented update event.
    if before == after:
        return serialize(row)
    row.content = after
    db.add(GlossaryRevision(entry_id=row.id, revision=edit.revision + 1,
        before=before, after=after, actor_id=actor.id, actor_name=actor.display_name,
        reason=edit.reason.strip()))
    try:
        db.commit()
    except (StaleDataError, IntegrityError):
        db.rollback()
        raise HTTPException(409, '词条已更新，请刷新后再保存')
    db.refresh(row)
    return serialize(row)


def history(db, entry_id):
    get_entry(db, entry_id)
    return [dict(revision=r.revision, before=r.before, after=r.after,
        actor_id=r.actor_id, actor_name=r.actor_name, reason=r.reason,
        created_at=r.created_at.isoformat()) for r in db.scalars(select(GlossaryRevision)
            .where(GlossaryRevision.entry_id == entry_id)
            .order_by(GlossaryRevision.revision.desc())).all()]
