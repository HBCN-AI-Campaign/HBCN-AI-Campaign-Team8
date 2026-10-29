"""Read DTOs only: keep current evidence, load full stored audits on demand."""
from types import SimpleNamespace

from sqlalchemy import select, text

from .. import models


_INTERNAL_FIELDS = {'_rule_fields', '_auto_adoptions'}
_PARSING_DETAILS = {'facility_context', 'page_diagnostics', 'field_diagnostics'}


def display_fields(fields):
    """Preserve business values and current field evidence without duplicate snapshots.

    Original field status/value/revision remain for version-bound human assertions.
    No value, candidate, quote or current evidence is truncated or deduplicated.
    """
    fields = fields or {}
    result = {key: value for key, value in fields.items() if key not in _INTERNAL_FIELDS}
    current = isinstance(fields.get('_parsing_current'), dict)
    for name in ('_parsing', '_parsing_current'):
        if not isinstance(fields.get(name), dict):
            continue
        parsing = {key: value for key, value in fields[name].items() if key not in _PARSING_DETAILS}
        if name == '_parsing' and current:
            parsing['fields'] = {key: {**{k: v for k, v in audit.items() if k != 'machine'},
                'machine': {k: v for k, v in (audit.get('machine') or {}).items() if k == 'revision'}}
                for key, audit in (parsing.get('fields') or {}).items()}
        result[name] = parsing
    return result


# Project inside PostgreSQL: returning the full JSON to Python already costs the
# measured transfer time. This SELECT never replaces ORM Document.fields.
_DISPLAY_FIELDS_SQL = """
SELECT d.id, d.doc_code, d.type_code, d.pdf_file, d.field_sources,
       (SELECT jsonb_object_agg(f.key,
         CASE WHEN f.key IN ('_parsing', '_parsing_current') AND jsonb_typeof(f.value) = 'object'
           THEN (f.value - ARRAY['facility_context', 'page_diagnostics', 'field_diagnostics'])
             || CASE WHEN f.key = '_parsing' AND jsonb_typeof(d.fields::jsonb -> '_parsing_current') = 'object'
                THEN jsonb_build_object('fields', COALESCE(
                  (SELECT jsonb_object_agg(a.key, (a.value - 'machine') || jsonb_build_object('machine',
                    CASE WHEN a.value -> 'machine' ? 'revision'
                      THEN jsonb_build_object('revision', a.value -> 'machine' -> 'revision')
                      ELSE '{}'::jsonb END))
                   FROM jsonb_each(CASE WHEN jsonb_typeof(f.value -> 'fields') = 'object'
                        THEN f.value -> 'fields' ELSE '{}'::jsonb END) a), '{}'::jsonb))
                ELSE '{}'::jsonb END
           ELSE f.value END)
        FROM jsonb_each(COALESCE(d.fields::jsonb, '{}'::jsonb)) f
        WHERE f.key NOT IN ('_rule_fields', '_auto_adoptions')) AS fields
FROM documents d WHERE d.task_id = :task_id ORDER BY d.id
"""


def documents_for_display(db, task_id, *, include_audit=False):
    """Detached read objects; a compact read must never alter identity-map inputs."""
    if db.bind.dialect.name == 'postgresql' and not include_audit:
        rows = db.execute(text(_DISPLAY_FIELDS_SQL), {'task_id': task_id}).mappings().all()
    else:
        rows = db.execute(select(models.Document.id, models.Document.doc_code,
            models.Document.type_code, models.Document.pdf_file, models.Document.field_sources,
            models.Document.fields).where(models.Document.task_id == task_id)
            .order_by(models.Document.id)).mappings().all()
    records = db.scalars(select(models.FieldVerification).where(models.FieldVerification.task_id == task_id)).all()
    by_document = {}
    for record in records:
        by_document.setdefault(record.doc_id, []).append(record)
    return [SimpleNamespace(**{**row, 'fields': row['fields'] if include_audit else display_fields(row['fields'])},
                            field_verifications=by_document.get(row['id'], [])) for row in rows]


def display_review(findings, decision_model):
    """Drop execution copies, not conclusions, rule originals or source evidence."""
    displayed = []
    for finding in findings or []:
        item = {key: value for key, value in finding.items() if key not in {'c1', 'model_trace'}}
        if isinstance(item.get('c1_review'), dict):
            item['c1_review'] = {key: value for key, value in item['c1_review'].items()
                                 if key not in {'trace', 'model_trace'}}
        displayed.append(item)
    model = {key: value for key, value in (decision_model or {}).items() if key not in {'runs', 'calls'}}
    if isinstance(model.get('field_resolution'), dict):
        model['field_resolution'] = {key: value for key, value in model['field_resolution'].items()
                                     if key != 'model_trace'}
    return displayed, model


_REVIEW_FIELDS_SQL = """
SELECT r.id, r.task_id, r.input_hash, r.status, r.created_at, r.advisories,
       (SELECT COALESCE(jsonb_agg(
           (f.value - ARRAY['c1', 'model_trace']) ||
           CASE WHEN jsonb_typeof(f.value -> 'c1_review') = 'object'
             THEN jsonb_build_object('c1_review', (f.value -> 'c1_review') - ARRAY['trace', 'model_trace'])
             ELSE '{}'::jsonb END ORDER BY f.ordinality), '[]'::jsonb)
        FROM jsonb_array_elements(COALESCE(NULLIF(r.findings::jsonb, 'null'::jsonb), '[]'::jsonb)) WITH ORDINALITY f) AS findings,
       (COALESCE(NULLIF(r.decision_model::jsonb, 'null'::jsonb), '{}'::jsonb) - ARRAY['runs', 'calls']) ||
           CASE WHEN jsonb_typeof(r.decision_model::jsonb -> 'field_resolution') = 'object'
             THEN jsonb_build_object('field_resolution', (r.decision_model::jsonb -> 'field_resolution') - 'model_trace')
             ELSE '{}'::jsonb END AS decision_model
FROM business_review_runs r WHERE r.task_id = :task_id ORDER BY r.id DESC LIMIT 1
"""


def review_for_display(db, task_id, *, include_audit=False):
    from .service import latest_review_run
    if include_audit:
        return latest_review_run(db, task_id)
    if db.bind.dialect.name == 'postgresql':
        row = db.execute(text(_REVIEW_FIELDS_SQL), {'task_id': task_id}).mappings().first()
    else:
        row = db.execute(select(models.BusinessReviewRun.id, models.BusinessReviewRun.task_id,
            models.BusinessReviewRun.input_hash, models.BusinessReviewRun.status,
            models.BusinessReviewRun.created_at, models.BusinessReviewRun.advisories,
            models.BusinessReviewRun.findings, models.BusinessReviewRun.decision_model)
            .where(models.BusinessReviewRun.task_id == task_id)
            .order_by(models.BusinessReviewRun.id.desc()).limit(1)).mappings().first()
    if row is None:
        return None
    findings, model = display_review(row['findings'], row['decision_model'])
    return SimpleNamespace(**{**row, 'findings': findings, 'decision_model': model})
