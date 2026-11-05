"""Business database: explicit PostgreSQL schema; SQLite only in isolated tests."""
import re

from sqlalchemy import create_engine, text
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
    """FastAPI 依赖：按请求提供一个数据库会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
