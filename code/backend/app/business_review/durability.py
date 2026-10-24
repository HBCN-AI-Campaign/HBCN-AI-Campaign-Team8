"""Business attempt persistence using upstream checkpointers and execution locks.

SQLite/file locks support one host. PostgreSQL uses a dedicated session advisory
lock; it must be configured explicitly and verified in the deployment environment.
Neither lock-file existence nor elapsed time proves a worker has stopped.
"""
from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from functools import lru_cache
import hashlib
from importlib.metadata import version
import os
from pathlib import Path

import aiosqlite
from filelock import Timeout, UnixFileLock, WindowsFileLock
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from sqlalchemy import text

from .contracts import Evidence, FacilityAssessment, FacilityTermsAssessment, Finding, ReviewDocument, ReviewReport, Snapshot


class RecoveryConflict(Exception):
    pass


@lru_cache(maxsize=1)
def implementation_digest():
    root=Path(__file__).parent
    digest=hashlib.sha256()
    for name in ("durability.py","graph.py","rules.py","trade_dates.py","trade_terms.py","trade_goods.py","goods_review.py","trade_prices.py","trade_parties.py","decision.py","decision_service.py","llm.py","contracts.py","catalog.py","facility.py","facility_terms.py","adapter.py","service.py","supplements.py"):
        digest.update(name.encode());digest.update((root/name).read_bytes())
    for name in ("facility.py","records.py","term_facts.py","normalization.py"):
        digest.update(f"parsing/{name}".encode());digest.update((root.parent/"parsing"/name).read_bytes())
    for package in ("langgraph","langchain-core","langgraph-checkpoint","langgraph-checkpoint-sqlite",
                    "langgraph-checkpoint-postgres","filelock","python-dateutil","pdfplumber"):
        digest.update(f"{package}:{version(package)}".encode())
    from .decision_service import configured_decision
    digest.update(configured_decision().fingerprint.encode())
    return digest.hexdigest()


# Bind the version to this loaded worker, not to files edited during a run.
# Deployments must start workers from an immutable release directory.
implementation_digest()


def _local_root(db):
    from ..config import UPLOAD_DIR
    # Do not put connection strings or credentials into paths/logs.
    namespace=hashlib.sha256(str(db.get_bind().url).encode()).hexdigest()[:24]
    root=Path(UPLOAD_DIR)/"business-review-state"/namespace
    root.mkdir(parents=True,exist_ok=True)
    return root


@contextmanager
def execution_lock(db, task_id):
    """Keep the lock for the whole claim/execute/publish interval, fail fast."""
    from fastapi import HTTPException
    engine=db.get_bind()
    if engine.dialect.name=="postgresql":
        key=int.from_bytes(hashlib.sha256(f"business-review:{task_id}".encode()).digest()[:8],"big",signed=True)
        # Dedicated connection: ORM commits must not release this session lock.
        with engine.connect() as conn:
            acquired=conn.execute(text("SELECT pg_try_advisory_lock(:key)"),{"key":key}).scalar()
            if not acquired:raise HTTPException(409,"审核任务仍有执行者，请稍后刷新；不能重复启动或恢复")
            try:yield
            finally:
                try:conn.execute(text("SELECT pg_advisory_unlock(:key)"),{"key":key})
                except BaseException:
                    # A pooled session must never retain an unaccounted lock.
                    conn.invalidate()
                    raise
    elif engine.dialect.name=="sqlite":
        lock_type=WindowsFileLock if os.name=="nt" else UnixFileLock
        lock=lock_type(str(_local_root(db)/f"task-{task_id}.lock"),timeout=0)
        try:lock.acquire()
        except Timeout:raise HTTPException(409,"审核任务仍有执行者，请稍后刷新；不能重复启动或恢复")
        try:yield
        finally:lock.release()
    else:
        raise HTTPException(503,"当前数据库尚未配置业务审核执行锁")


@asynccontextmanager
async def checkpoint_store(db):
    # Strict allowlist; no pickle and no arbitrary module reconstruction.
    serde=JsonPlusSerializer(pickle_fallback=False,allowed_json_modules=[],
        allowed_msgpack_modules=[Snapshot,ReviewDocument,Evidence,Finding,ReviewReport,FacilityAssessment,FacilityTermsAssessment])
    if db.get_bind().dialect.name=="sqlite":
        async with aiosqlite.connect(str(_local_root(db)/"checkpoints.sqlite"),timeout=10) as conn:
            await conn.execute("PRAGMA synchronous=FULL")
            saver=AsyncSqliteSaver(conn,serde=serde)
            await saver.setup()
            yield saver
    else:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        dsn=os.environ.get("BUSINESS_REVIEW_CHECKPOINT_POSTGRES_DSN")
        if not dsn:raise RuntimeError("PostgreSQL business checkpoints are not configured")
        async with AsyncPostgresSaver.from_conn_string(dsn,serde=serde) as saver:
            await saver.setup()
            yield saver
