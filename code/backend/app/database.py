"""Business database: explicit PostgreSQL schema; SQLite only in isolated tests."""
import re
import time

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import settings

def make_business_engine(url=None, *, schema=None, mode=None):
    url = url if url is not None else settings.DATABASE_URL
    mode = mode or settings.BUSINESS_EXECUTION_MODE
    schema = schema if schema is not None else settings.BUSINESS_DATABASE_SCHEMA
    if not url:
        raise RuntimeError("DATABASE_URL is required; production has no SQLite fallback")
    if url.startswith('sqlite'):
        if mode != 'isolated_test':
            raise RuntimeError("SQLite is supported only with BUSINESS_EXECUTION_MODE=isolated_test")
        return create_engine(url, connect_args={"check_same_thread": False}, future=True)
    if not url.startswith('postgresql+psycopg2:') or mode != 'postgres':
        raise RuntimeError("Persistent business execution requires postgresql+psycopg2")
    if (not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', schema or '') or schema == 'public'
            or schema.startswith(('pg_', 'hbcn_rag', 'rag_'))):
        raise RuntimeError("BUSINESS_DATABASE_SCHEMA must name an isolated non-public business schema")
    return create_engine(url, connect_args={"options": f"-csearch_path={schema},pg_catalog"},
        echo=False, future=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_pre_ping=settings.DB_POOL_PRE_PING,
        pool_recycle=settings.DB_POOL_RECYCLE,
    )


engine = make_business_engine()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

Base = declarative_base()


def verify_business_schema(bind=engine):
    if bind.dialect.name == 'sqlite':
        if settings.BUSINESS_EXECUTION_MODE != 'isolated_test':
            raise RuntimeError('SQLite cannot run the production API')
        Base.metadata.create_all(bind=bind)
        return
    with bind.connect() as connection:
        actual = connection.execute(text('SELECT current_schema()')).scalar_one()
        if actual != settings.BUSINESS_DATABASE_SCHEMA:
            raise RuntimeError('Business schema is not provisioned or search_path differs')
        for table in ('execution_requests', 'review_tasks', 'procrastinate_jobs', 'procrastinate_workers'):
            exists = connection.execute(text('SELECT to_regclass(:name)'), {'name': table}).scalar_one()
            if exists is None:
                raise RuntimeError('Business/queue schema needs explicit migration: python -m app.execution.migrate')


def get_db():
    """FastAPI 依赖：按请求提供一个数据库会话。

    team08 共享 PG 账号，实例级 max_connections 常被多人占满。并发峰值下
    新建连接可能被服务端 FATAL（too many connections）拒绝。这里对「连接建立
    失败」做有限重试（短暂退避后复用池内已释放的连接），把偶发 500 吸收掉。
    """
    db = SessionLocal()
    try:
        _ensure_connection(db)
        yield db
    finally:
        db.close()


# 仅对「连接数超限 / 连接建立失败」这类瞬时错误重试；SQL 语义错误不重试。
_RETRYABLE_HINTS = ("too many connections", "could not initiate gssapi",
                    "connection to server", "server closed the connection")


def _ensure_connection(db, *, attempts: int = 4, backoff: float = 0.4):
    """在交给路由前先强制 checkout 一条连接；失败则退避重试。"""
    last: Exception | None = None
    for i in range(attempts):
        try:
            db.execute(text("SELECT 1"))
            return
        except OperationalError as exc:
            last = exc
            msg = str(exc).lower()
            if not any(h in msg for h in _RETRYABLE_HINTS):
                raise
            db.rollback()
            if i < attempts - 1:
                time.sleep(backoff * (i + 1))  # 0.4s, 0.8s, 1.2s 递增退避
    raise last
