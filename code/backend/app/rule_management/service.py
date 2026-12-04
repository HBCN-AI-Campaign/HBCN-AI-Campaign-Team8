"""Database-backed rule edits; no SDK, queue, task, or in-memory save path."""
from copy import deepcopy

from sqlalchemy import inspect, select, update
from sqlalchemy.exc import DBAPIError

from ..models import Role
from .catalog import digest, field_catalog, initial_catalog
from .models import RuleHead, RuleRevision
from .schemas import RuleEdit


class CatalogUnavailable(RuntimeError):
    pass


class VersionConflict(ValueError):
    pass


def require_editor(actor):
    if (not actor.is_active or actor.role not in {Role.REVIEWER, Role.OPERATOR}
            or type(actor.id) is not int or actor.id < 1):
        raise PermissionError("经办人或复核人可维护规则")


def require_ready(db):
    inspector = inspect(db.connection())
    if not all(inspector.has_table(name) for name in
               (RuleHead.__tablename__, RuleRevision.__tablename__)):
        raise CatalogUnavailable("规则维护尚未迁移；请由 QA 执行显式模块迁移，保存未发生")
    if db.scalar(select(RuleHead.rule_id).limit(1)) is None:
        raise CatalogUnavailable("规则目录尚未初始化；请由 QA 执行显式模块迁移，保存未发生")


def initialize(db):
    """Explicit provisioning only. Caller owns transaction and schema."""
    from .rule_sets import initialize_sets
    initialize_sets(db)
    definitions = initial_catalog()
    existing = set(db.scalars(select(RuleHead.rule_id)))
    for definition in definitions:
        rid = definition["rule_id"]
        if rid in existing:
            continue
        db.add(RuleHead(rule_id=rid, current_version=1))
        db.flush()
        db.add(RuleRevision(rule_id=rid, version=1, content_hash=digest(definition),
            definition=definition, enabled=definition["enabled"], previous_version=None,
            actor_id=None, actor_name="系统规则基线", action="baseline_import",
            reason="从实际注册规则与原来源导入；非业务演示数据"))
    db.flush()
    return len(set(db.scalars(select(RuleHead.rule_id))))


def serialize(row):
    stamp = row.created_at
    # SQLite strips timezone; ISO remains explicit for the offline/PG contract.
    import datetime as dt
    if stamp and stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return {**deepcopy(row.definition), "version": row.version, "content_hash": row.content_hash,
            "audit": dict(actor_id=row.actor_id, actor_name=row.actor_name, action=row.action,
                          previous_version=row.previous_version, reason=row.reason,
                          created_at=stamp.isoformat() if stamp else None)}


def get_revision(db, rule_id, version=None):
    require_ready(db)
    current_requested = version is None
    if version is None:
        version = db.scalar(select(RuleHead.current_version).where(RuleHead.rule_id == rule_id))
    row = db.get(RuleRevision, (rule_id, version)) if version is not None else None
    if row is None:
        raise LookupError("规则或版本不存在")
    if current_requested and row.definition.get("deleted"):
        raise LookupError("规则已删除")
    return serialize(row)


def _current_rows(db, rule_set_id=None):
    # Read the actual revisions once; no schema/existence probes on this path.
    try:
        query = select(RuleRevision).join(RuleHead,
            (RuleRevision.rule_id == RuleHead.rule_id) & (RuleRevision.version == RuleHead.current_version))
        if rule_set_id is not None:query=query.where(RuleHead.rule_set_id==rule_set_id)
        rows = db.scalars(query).all()
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) == '42P01' or 'no such table' in str(exc.orig):
            raise CatalogUnavailable("规则维护尚未迁移；请由 QA 执行显式模块迁移，保存未发生") from exc
        raise
    if not rows and rule_set_id is None:
        raise CatalogUnavailable("规则目录尚未初始化；请由 QA 执行显式模块迁移，保存未发生")
    return rows


def list_rules(db, rule_set_id=None):
    return sorted([serialize(row) for row in _current_rows(db,rule_set_id) if not row.definition.get("deleted")],
                  key=lambda row: (row["rule_no"], row["sub_no"]))


def delete_rule(db, rule_id, expected_version, reason, actor):
    """Remove a rule from current use while preserving its immutable history."""
    require_editor(actor)
    current = get_revision(db, rule_id)
    if current["version"] != expected_version:
        raise VersionConflict("规则版本已变化；请刷新目录后重试")
    definition = {key: deepcopy(value) for key, value in current.items()
                  if key not in {"version", "content_hash", "audit"}}
    definition["enabled"] = False
    definition["deleted"] = True
    version = current["version"] + 1
    changed = db.execute(update(RuleHead).where(RuleHead.rule_id == rule_id,
        RuleHead.current_version == expected_version).values(current_version=version)
        .execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        raise VersionConflict("规则版本发生并发修改；请刷新目录后重试")
    row = RuleRevision(rule_id=rule_id, version=version, content_hash=digest(definition),
        definition=definition, enabled=False, previous_version=expected_version,
        actor_id=actor.id, actor_name=actor.display_name, action="delete",
        reason=reason,)
    db.add(row)
    db.flush()
    return serialize(row)


def history(db, rule_id):
    require_ready(db)
    rows = [serialize(row) for row in db.scalars(select(RuleRevision).where(
        RuleRevision.rule_id == rule_id).order_by(RuleRevision.version.desc()))]
    if not rows:
        raise LookupError("规则或版本不存在")
    return rows


def save_revision(db, rule_id, edit: RuleEdit, actor):
    require_editor(actor)
    current = get_revision(db, rule_id)
    if current["version"] != edit.expected_version:
        raise VersionConflict("规则已被其他人更新；请重新读取后再保存，原编辑尚未保存")
    refs = [(item.document_type, item.field_key) for item in edit.dependencies]
    from .rule_sets import set_field_catalog
    rule_set_id=db.get(RuleHead,rule_id).rule_set_id
    known = {(row["document_type"], row["field_key"]) for row in set_field_catalog(db,rule_set_id)}
    if len(refs) != len(set(refs)) or any(ref not in known for ref in refs):
        raise ValueError("关联字段必须唯一且属于固定材料/字段目录")
    data_ids = [(item.library, str(item.document_id)) for item in edit.data_dependencies]
    if len(data_ids) != len(set(data_ids)):
        raise ValueError("同一条规则不能重复绑定同一份公共资料")
    editable = edit.model_dump(mode="json", exclude={"expected_version", "reason"})
    if edit.data_dependencies:
        from ..assistant_rule_data_sources import resolve_rule_data_dependency
        former = {(item.get("library", "shared"), item["document_id"]): item
                  for item in current.get("data_dependencies") or []}
        for item, saved in zip(edit.data_dependencies, editable["data_dependencies"]):
            document_id = str(item.document_id)
            previous = former.get((item.library, document_id), {})
            expected_sha = item.content_sha256 or previous.get("content_sha256")
            saved.update(resolve_rule_data_dependency(db,
                {**saved, "content_sha256": expected_sha}, actor.id))
            if saved["content_sha256"] == previous.get("content_sha256"):
                for key in ("purpose", "applicability"):
                    if key not in item.model_fields_set:
                        saved[key] = previous.get(key) or ""
    definition = {key: deepcopy(value) for key, value in current.items()
                  if key not in {"version", "content_hash", "audit"}}
    definition.update(editable)
    version = current["version"] + 1
    changed = db.execute(update(RuleHead).where(RuleHead.rule_id == rule_id,
        RuleHead.current_version == edit.expected_version).values(current_version=version)
        .execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        raise VersionConflict("规则版本发生并发修改；请重新读取后保存")
    row = RuleRevision(rule_id=rule_id, version=version, content_hash=digest(definition),
        definition=definition, enabled=edit.enabled, previous_version=edit.expected_version,
        actor_id=actor.id, actor_name=actor.display_name, action="new_version", reason=edit.reason)
    db.add(row)
    db.flush()
    return serialize(row)


def capture_snapshot(db, rule_set_id='disbursement'):
    """Call once at explicit review submission, then persist in execution payload."""
    from .rule_sets import get_rule_set
    selected=get_rule_set(db,rule_set_id)
    if not selected['enabled']:raise ValueError('规则集尚未启用，请先导入或启用')
    rows = _current_rows(db,rule_set_id)  # one SQL query freezes active and deleted revisions together
    rules = {row.rule_id: serialize(row) for row in rows if not row.definition.get("deleted")}
    deleted = {row.rule_id: serialize(row) for row in rows if row.definition.get("deleted")}
    from ..review_model_settings import selected_model
    return {"format": "rule-settings-snapshot/1", "rules": rules, "deleted_rules": deleted,
            'rule_set_id':rule_set_id,'definition':deepcopy(selected['definition']),
            'definition_hash':digest(selected['definition']), 'rule_set_version':selected['version'],
            "review_model": selected_model(db),
            "snapshot_hash": digest({key: [row["version"], row["content_hash"]]
                                     for key, row in sorted({**rules, **deleted}.items())})}
