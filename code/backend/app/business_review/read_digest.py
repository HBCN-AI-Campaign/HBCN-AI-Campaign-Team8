"""Bounded read-only digest reuse, validated against current rows and PDF bytes.

The cache stores only the existing input_fingerprint result. It never stores or
trusts a review's is_current flag, findings or disposition. Write paths still use
the original fingerprint and their existing locks.
"""
from collections import OrderedDict
import hashlib
import json
from threading import Lock
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from .. import models
from .service import CASE_CUSTOMER_KEYS, _json_safe, _pdf_content_fingerprint, input_fingerprint


_CACHE = OrderedDict()
_LOCK = Lock()
_LIMIT = 32
_HEADER = ('task_code', 'borrower', 'drawdown_currency', 'drawdown_amount', *CASE_CUSTOMER_KEYS, 'association_data')
_ROWS_SQL = """
SELECT d.id, d.pdf_file,
       encode(sha256(convert_to(jsonb_build_array(
         d.id, d.doc_code, d.type_code, d.fields, d.field_sources, d.pdf_file,
         COALESCE((SELECT jsonb_agg(to_jsonb(v) ORDER BY v.id)
                   FROM field_verifications v WHERE v.doc_id = d.id), '[]'::jsonb)
       )::text, 'UTF8')), 'hex') AS signature
FROM documents d WHERE d.task_id = :task_id ORDER BY d.id
"""


def _signature(db, task_id):
    header = db.execute(select(*(getattr(models.ReviewTask, k) for k in _HEADER))
                        .where(models.ReviewTask.id == task_id)).mappings().one()
    if db.get_bind().dialect.name == 'postgresql':
        rows = db.execute(text(_ROWS_SQL), {'task_id': task_id}).mappings().all()
    else:
        # Isolated SQLite tests have no PostgreSQL binary digest functions.
        rows = []
        docs = db.execute(select(models.Document.__table__)
                          .where(models.Document.task_id == task_id).order_by(models.Document.id)).mappings()
        for doc in docs:
            assertions = db.execute(select(models.FieldVerification.__table__)
                .where(models.FieldVerification.doc_id == doc['id'])
                .order_by(models.FieldVerification.id)).mappings().all()
            encoded = json.dumps([dict(doc), [dict(v) for v in assertions]], default=str,
                                 ensure_ascii=True, sort_keys=True)
            rows.append({'id': doc['id'], 'pdf_file': doc['pdf_file'],
                         'signature': hashlib.sha256(encoded.encode()).hexdigest()})
    # Rehash actual bytes on every read; timestamps and old OCR hashes are not proof.
    proof = (json.dumps(_json_safe(dict(header)), sort_keys=True),
             tuple((r['id'], r['signature'], r['pdf_file'],
                    _pdf_content_fingerprint(r['pdf_file'])) for r in rows))
    return dict(header), proof


def input_digest_for_display(db, task):
    """Return the original digest only after revalidating all its dependencies.

Cold reads retain the full algorithm. A changed field/source/assertion/original
or task header invalidates reuse. Unflushed ORM edits use the original algorithm.
"""
    if db.new or db.dirty or db.deleted:
        return input_fingerprint(task)
    header, proof = _signature(db, task.id)
    key = (db.get_bind(), task.id, proof)
    with _LOCK:
        digest = _CACHE.get(key)
        if digest is not None:
            _CACHE.move_to_end(key)
            return digest
    docs = db.scalars(select(models.Document).where(models.Document.task_id == task.id)
        .options(selectinload(models.Document.field_verifications))
        .execution_options(populate_existing=True)).all()
    digest = input_fingerprint(SimpleNamespace(**header, documents=docs))
    _, after = _signature(db, task.id)
    if proof != after:
        raise HTTPException(409, detail='材料在读取期间发生变化，请刷新后重试')
    with _LOCK:
        _CACHE[key] = digest
        _CACHE.move_to_end(key)
        while len(_CACHE) > _LIMIT:
            _CACHE.popitem(last=False)
    return digest
