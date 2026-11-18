from __future__ import annotations

import hashlib
from copy import deepcopy
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, Text, UniqueConstraint, cast, func, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.schema import CreateSchema

from .config import settings
from .database import ResourceError, sql_engine


class DocumentWithdrawn(ResourceError):
    """A withdrawn source cannot be republished by an in-flight worker."""


class DocumentConflict(ResourceError):
    pass


def utc_now():
    return datetime.now(timezone.utc)


def data_root() -> Path:
    path = Path(settings.RAG_DATA_DIR)
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / path
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


class DocumentStore:
    def __init__(self, *, engine=None, schema=None, root=None):
        self.engine = engine if engine is not None else sql_engine()
        self.root = root
        schema = settings.RAG_DATABASE_SCHEMA if schema is None else schema
        metadata = MetaData(schema=schema)
        self.table = Table(
            "documents", metadata,
            Column("id", String(36), primary_key=True),
            Column("name", Text, nullable=False),
            Column("scope", String(32), nullable=False),
            Column("sha256", String(64), nullable=False),
            Column("embedding_model", String(128), nullable=False),
            Column("state", String(24), nullable=False),
            Column("stage", String(24), nullable=False),
            Column("content_type", String(128), nullable=False),
            Column("size_bytes", Integer, nullable=False),
            Column("chunk_count", Integer, nullable=False, default=0),
            Column("error", Text),
            Column("pages", JSONB, nullable=False),
            Column("provenance", JSONB, nullable=False),
            Column("events", JSONB, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
            Column("updated_at", DateTime(timezone=True), nullable=False),
            UniqueConstraint("scope", "sha256", "embedding_model", name="document_content_version"),
        )
        self.corrections = Table(
            "document_text_corrections", metadata,
            Column("id", String(36), primary_key=True),
            Column("document_id", String(36), nullable=False, index=True),
            Column("source_sha256", String(64), nullable=False),
            Column("before_parsed_sha256", String(64), nullable=False),
            Column("after_parsed_sha256", String(64), nullable=False),
            Column("before_report_sha256", String(64), nullable=False),
            Column("after_report_sha256", String(64), nullable=False),
            Column("actor", Text, nullable=False),
            Column("reason", String(32), nullable=False),
            Column("changes", JSONB, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        )
        with self.engine.begin() as connection:
            connection.execute(CreateSchema(schema, if_not_exists=True))
        metadata.create_all(self.engine)

    def create(self, name: str, scope: str, content: bytes, content_type: str, provenance: dict | None = None):
        document_id = str(uuid.uuid4())
        now = utc_now()
        digest = hashlib.sha256(content).hexdigest()
        event = {"stage": "received", "label": "文件已接收", "at": now.isoformat()}
        statement = pg_insert(self.table).values(
            id=document_id, name=Path(name.replace("\\", "/")).name, scope=scope,
            sha256=digest, embedding_model=settings.EMBEDDING_MODEL,
            state="queued", stage="received", content_type=content_type, size_bytes=len(content),
            chunk_count=0, error=None, pages=[], provenance=provenance or {}, events=[event], created_at=now, updated_at=now,
        ).on_conflict_do_nothing(constraint="document_content_version").returning(self.table.c.id)
        with self.engine.begin() as connection:
            created = connection.execute(statement).scalar_one_or_none()
            if created is None:
                existing = connection.execute(select(self.table).where(
                    self.table.c.scope == scope,
                    self.table.c.sha256 == digest,
                    self.table.c.embedding_model == settings.EMBEDDING_MODEL,
                )).mappings().one()
                return dict(existing), False
        path = self.original_path(document_id)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        except OSError:
            self.set_stage(document_id, "failed", "文件保存失败", state="failed", error="文件保存失败")
            raise
        return self.get(document_id), True

    def original_path(self, document_id: str) -> Path:
        normalized = str(uuid.UUID(document_id))
        return (self.root or data_root()) / "originals" / normalized / "original"

    def set_retrieval(self, document_id, chunks, *, enabled, expected_sha256, actor):
        """Reversible visibility only; no parsing, embedding or quality approval."""
        with self.engine.begin() as connection:
            row = connection.execute(select(self.table).where(
                self.table.c.id == document_id).with_for_update()).mappings().first()
            if not row or row["state"] == "withdrawn":
                raise LookupError("文档不存在")
            if row["sha256"] != expected_sha256 or row["state"] != "ready":
                raise DocumentConflict("仅可停启处理完成且版本一致的文档")
            now = utc_now()
            provenance = {**row["provenance"], "retrieval_enabled": enabled}
            connection.execute(update(chunks).where(chunks.c.document_id == document_id).values(searchable=enabled))
            connection.execute(update(self.table).where(self.table.c.id == document_id).values(
                provenance=provenance, updated_at=now,
                events=[*row["events"], {"stage": "retrieval_enabled" if enabled else "retrieval_disabled",
                    "label": "已启用检索" if enabled else "已停用检索", "at": now.isoformat(), "actor": actor}]))
            return dict(connection.execute(select(self.table).where(self.table.c.id == document_id)).mappings().one())

    def get(self, document_id: str):
        with self.engine.connect() as connection:
            row = connection.execute(select(self.table).where(self.table.c.id == document_id)).mappings().first()
        return dict(row) if row else None

    def set_stage(self, document_id: str, stage: str, label: str, **values):
        now = utc_now()
        with self.engine.begin() as connection:
            row = connection.execute(select(self.table.c.events, self.table.c.state).where(self.table.c.id == document_id).with_for_update()).first()
            if not row:
                raise LookupError("文档不存在")
            if row.state == "withdrawn":
                raise DocumentWithdrawn("文档已撤回，不能继续发布")
            events = [*row[0], {"stage": stage, "label": label, "at": now.isoformat()}]
            connection.execute(update(self.table).where(self.table.c.id == document_id).values(
                stage=stage, updated_at=now, events=events, **values,
            ))

    def withdraw(self, document_id, chunks, *, expected_sha256, reason):
        """Invalidate document and all vector/lexical visibility in one transaction.

        Raw data is retained for an independently authorized retention process.
        The document lock also fences the worker's final publication transaction.
        """
        with self.engine.begin() as connection:
            connection.execute(select(func.set_config("lock_timeout", "5000", True)))
            connection.execute(select(func.set_config("statement_timeout", "10000", True)))
            row = connection.execute(select(self.table).where(self.table.c.id == document_id).with_for_update()).mappings().first()
            if not row:
                raise LookupError("文档不存在")
            if row["sha256"] != expected_sha256:
                raise DocumentConflict("文档版本不匹配，请重新核对")
            if row["state"] == "withdrawn":
                return dict(row)
            now = utc_now()
            connection.execute(update(chunks).where(chunks.c.document_id == document_id).values(searchable=False))
            connection.execute(update(self.table).where(self.table.c.id == document_id).values(
                state="withdrawn", stage="withdrawn", error=None, updated_at=now,
                provenance={**row['provenance'], 'withdrawn_from_state': row['state']},
                events=[*row["events"], {"stage": "withdrawn", "label": "文档已撤回", "reason": reason,
                                       "actor": "trusted_service", "at": now.isoformat()}],
            ))
            return dict(connection.execute(select(self.table).where(self.table.c.id == document_id)).mappings().one())

    def restore(self, document_id, chunks, *, expected_sha256):
        """Explicitly re-add a completed source; duplicate uploads never call this."""
        with self.engine.begin() as connection:
            row = connection.execute(select(self.table).where(self.table.c.id == document_id)
                                     .with_for_update()).mappings().first()
            if not row:
                raise LookupError('文档不存在')
            if row['sha256'] != expected_sha256:
                raise DocumentConflict('文档版本不匹配')
            if row['state'] == 'ready':
                return dict(row)
            if (row['state'] != 'withdrawn' or row['provenance'].get('withdrawn_from_state') != 'ready'
                    or not row['pages'] or row['chunk_count'] <= 0):
                raise DocumentConflict('原资料尚未完成入库，不能直接恢复为可检索')
            now = utc_now()
            connection.execute(update(chunks).where(chunks.c.document_id == document_id).values(searchable=True))
            connection.execute(update(self.table).where(self.table.c.id == document_id).values(
                state='ready', stage='ready', updated_at=now,
                provenance={**row['provenance'], 'retrieval_enabled': True},
                events=[*row['events'], {'stage': 'restored', 'label': '用户重新添加资料', 'at': now.isoformat()}]))
            return dict(connection.execute(select(self.table).where(self.table.c.id == document_id)).mappings().one())

    def list(self):
        with self.engine.connect() as connection:
            rows = connection.execute(select(self.table).order_by(self.table.c.created_at.desc())).mappings().all()
        return [self.public(dict(row)) for row in rows]

    def review_quality(self, document_id, review, actor, *, chunks=None):
        from .document_quality import POLICY_VERSION, assess_pages
        with self.engine.begin() as connection:
            connection.execute(select(func.set_config("lock_timeout", "5000", True)))
            row = connection.execute(select(self.table).where(self.table.c.id == document_id).with_for_update()).mappings().first()
            if not row:
                raise LookupError("文档不存在")
            actor.require(row["scope"], "reviewer")
            report = assess_pages(row["pages"])
            if row["state"] not in {"quality_review", "ready"} or report["status"] != "quality_review":
                raise DocumentConflict("文档不处于可复核状态")
            if (review.expected_sha256 != row["sha256"] or review.expected_parsed_sha256 != report["parsed_sha256"]
                or review.expected_report_sha256 != report["report_sha256"]
                or report != row["provenance"].get("quality_report")):
                raise DocumentConflict("文档或质量报告已变化，请重新核对")
            if (row["provenance"].get("quality_review") or {}).get("report_sha256") == report["report_sha256"]:
                raise DocumentConflict("当前解析质量报告已完成复核")
            if review.decision == "approve" and (review.reason != "source_compared"
                or sorted(review.verified_units) != list(range(len(row["pages"])))):
                raise DocumentConflict("必须逐单元核对原件后才能放行")
            now = utc_now()
            provenance = {**row["provenance"], "quality_review": {"reviewer": actor.subject, "decision": review.decision,
                "reason": review.reason, "at": now.isoformat(), "report_sha256": report["report_sha256"]}}
            if review.decision == "approve":
                provenance["quality_approval"] = {"policy_version": POLICY_VERSION, "source_sha256": row["sha256"],
                    "parsed_sha256": report["parsed_sha256"], "report_sha256": report["report_sha256"],
                    "decision": "approve", "reviewer": actor.subject, "at": now.isoformat()}
            was_indexed = row["state"] == "ready"
            stage = ("quality_verified" if was_indexed else "quality_approved") if review.decision == "approve" else "quality_rejected"
            if review.decision == "approve" and was_indexed and chunks is not None:
                from sqlalchemy.dialects.postgresql import JSONB
                patch = cast({"quality_warning": False, "quality_review_status": "approved", "quality_reasons": []}, JSONB)
                connection.execute(update(chunks).where(chunks.c.document_id == document_id).values(
                    langchain_metadata=chunks.c.langchain_metadata.op("||")(patch)))
            if review.decision == "reject" and chunks is not None:
                connection.execute(update(chunks).where(chunks.c.document_id == document_id).values(searchable=False))
            connection.execute(update(self.table).where(self.table.c.id == document_id).values(
                state=("ready" if was_indexed else "queued") if review.decision == "approve" else "quality_rejected",
                stage=stage, updated_at=now,
                error=None if review.decision == "approve" else "解析复核发现内容不完整或识别错误；已停止该文档检索，请更正解析后重试",
                provenance=provenance, events=[*row["events"], {"stage": stage, "label": "解析质量复核已记录",
                    "actor": actor.subject, "decision": review.decision, "at": now.isoformat()}]))

    def correct_quality(self, document_id, correction, actor, chunks):
        """Save text and its audit record atomically; never approve or call providers."""
        from .document_quality import assess_pages
        with self.engine.begin() as connection:
            connection.execute(select(func.set_config("lock_timeout", "5000", True)))
            connection.execute(select(func.set_config("statement_timeout", "10000", True)))
            row = connection.execute(select(self.table).where(self.table.c.id == document_id).with_for_update()).mappings().first()
            if not row:
                raise LookupError("文档不存在")
            actor.require(row["scope"], "reviewer")
            report = assess_pages(row["pages"])
            allowed = row["state"] == "quality_review" or (row["state"] == "failed" and row["stage"] == "quality_rejected")
            if not allowed or report["status"] != "quality_review":
                raise DocumentConflict("请先取得当前待复核解析，不能修改已发布或隔离版本")
            if (row["sha256"] != correction.expected_sha256
                or report["parsed_sha256"] != correction.expected_parsed_sha256
                or report["report_sha256"] != correction.expected_report_sha256
                or row["provenance"].get("quality_report") != report):
                raise DocumentConflict("版本已变化，请重新核对")
            try:
                source_hash = hashlib.sha256(self.original_path(document_id).read_bytes()).hexdigest()
            except OSError:
                raise DocumentConflict("原件不可用，请先核对存储") from None
            if source_hash != row["sha256"]:
                raise DocumentConflict("原件已变化，请先核对存储")
            count = connection.execute(select(func.count()).select_from(self.corrections).where(
                self.corrections.c.document_id == document_id)).scalar_one()
            if count >= 20:
                raise DocumentConflict("已达到该文档修订上限，请核对原件与解析方案")
            pages, changes = deepcopy(row["pages"]), []
            for edit in correction.edits:
                if edit.unit_index >= len(pages) or pages[edit.unit_index]["text"] == edit.text:
                    raise DocumentConflict("单元不存在或文字没有变化")
                before = deepcopy(pages[edit.unit_index])
                page = pages[edit.unit_index]
                page["text"] = edit.text
                extraction = page.setdefault("extraction", {})
                extraction["review_reasons"] = sorted(set([*extraction.get("review_reasons", []), "manual_text_correction"]))
                changes.append({"unit_index": edit.unit_index, "before": before, "after": deepcopy(page)})
            if sum(len(item[side]["text"]) for item in changes for side in ("before", "after")) > 400000:
                raise DocumentConflict("本次修改前后文字过多，请分批核对")
            updated_report = assess_pages(pages)
            if updated_report["status"] != "quality_review":
                raise DocumentConflict("修订含乱码或没有有效文字，请核对输入")
            now, revision_id = utc_now(), str(uuid.uuid4())
            connection.execute(self.corrections.insert().values(
                id=revision_id, document_id=document_id, source_sha256=row["sha256"],
                before_parsed_sha256=report["parsed_sha256"], after_parsed_sha256=updated_report["parsed_sha256"],
                before_report_sha256=report["report_sha256"], after_report_sha256=updated_report["report_sha256"],
                actor=actor.subject, reason=correction.reason, changes=changes, created_at=now))
            provenance = {key: value for key, value in row["provenance"].items() if key not in {"quality_approval", "quality_review"}}
            provenance["quality_report"] = updated_report
            connection.execute(update(chunks).where(chunks.c.document_id == document_id).values(searchable=False))
            connection.execute(update(self.table).where(self.table.c.id == document_id).values(
                pages=pages, provenance=provenance, state="quality_review", stage="quality_corrected", chunk_count=0,
                error=None, updated_at=now, events=[*row["events"], {"stage": "quality_corrected",
                    "label": "解析文字已修订，须重新对照原件复核", "actor": actor.subject,
                    "revision_id": revision_id, "at": now.isoformat()}]))
            return dict(connection.execute(select(self.table).where(self.table.c.id == document_id)).mappings().one())

    def quality_corrections(self, document_id):
        # Private quality endpoint only; never add historical bodies to public()/chunk metadata.
        with self.engine.connect() as connection:
            rows = connection.execute(select(self.corrections).where(self.corrections.c.document_id == document_id)
                .order_by(self.corrections.c.created_at, self.corrections.c.id).limit(20)).mappings().all()
        return [dict(row) for row in rows]

    def recover_interrupted(self):
        """Fail unfinished jobs on exclusive single-instance startup; never replay providers."""
        now = utc_now()
        event = {"stage": "interrupted", "label": "服务重启中断了处理，等待显式重试", "at": now.isoformat()}
        with self.engine.begin() as connection:
            result = connection.execute(update(self.table).where(self.table.c.state.in_(["queued", "processing"])).values(
                state="failed", stage="interrupted", chunk_count=0,
                error="服务重启中断了处理，请重试该文档", updated_at=now,
                events=self.table.c.events.concat([event]),
            ))
        return result.rowcount

    def public(self, row):
        from .source_coverage import coverage_for_pages
        fields = ("id", "name", "scope", "sha256", "state", "stage", "size_bytes", "chunk_count", "error", "events", "provenance", "created_at", "updated_at")
        result = {key: row[key] for key in fields}
        report = row["provenance"].get("quality_report")
        if report:
            from .document_quality import POLICY_VERSION, approval_matches
            result["quality"] = {**report, "review_status": "recheck_required" if report.get("policy_version") != POLICY_VERSION
                else "approved" if approval_matches(row, report)
                else "pending" if report["status"] == "quality_review" else "not_required"}
        else:
            result["quality"] = None
        result["ingestion_status"] = {
            "ready": "ready_with_quality_warning" if result["quality"] and result["quality"]["review_status"] == "pending" else "complete",
            "quality_review": "stored_with_quality_warning",
            "quarantined": "stored_quarantined",
            "quality_rejected": "quality_rejected",
            "failed": "failed",
            "withdrawn": "withdrawn",
        }.get(row["state"], "processing")
        result["retrieval_enabled"] = row["provenance"].get("retrieval_enabled", True) is not False
        result["retrievable"] = result["retrieval_enabled"] and row["state"] == "ready" and row["chunk_count"] > 0
        result["run"] = ("DONE_WITH_WARNINGS" if result["ingestion_status"] in {
            "ready_with_quality_warning", "stored_with_quality_warning", "stored_quarantined", "quality_rejected", "withdrawn"}
            else "DONE" if row["state"] == "ready" else "FAILED" if row["state"] == "failed" else "RUNNING")
        result["page_count"] = len(row["pages"]) if row["pages"] and all(page["page"] is not None for page in row["pages"]) else None
        result["section_count"] = len(row["pages"])
        result["source_available"] = row["state"] != "withdrawn" and self.original_path(row["id"]).is_file()
        result["source_coverage"] = coverage_for_pages(row["pages"] or [])
        return result
