"""Explicit module provisioning; never called by API import or request."""
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..database import engine
from .models import TABLES
from .service import initialize


def migrate(bind=engine, *, isolated_test=False):
    if bind.dialect.name != "postgresql" and not (
            isolated_test and settings.BUSINESS_EXECUTION_MODE == "isolated_test"
            and bind.dialect.name == "sqlite"):
        raise RuntimeError("Production rule migration requires the configured business PostgreSQL schema")
    with bind.begin() as connection:
        if bind.dialect.name == "postgresql":
            actual = connection.execute(text("SELECT current_schema()")).scalar_one()
            if actual != settings.BUSINESS_DATABASE_SCHEMA or actual == "public":
                raise RuntimeError("Rule migration target differs from the isolated business schema")
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('hbcn_rule_management_migration'))"))
        for table in TABLES:
            table.create(connection, checkfirst=True)
        if bind.dialect.name == "postgresql":
            connection.execute(text("""
                CREATE OR REPLACE FUNCTION rule_management_reject_revision_change()
                RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'Rule revisions are append-only'; END; $$
            """))
            exists = connection.execute(text("""
                SELECT 1 FROM pg_trigger
                WHERE tgrelid = 'rule_management_revisions'::regclass
                  AND tgname = 'rule_management_revision_immutable'
            """)).first()
            if not exists:
                connection.execute(text("""
                    CREATE TRIGGER rule_management_revision_immutable
                    BEFORE UPDATE OR DELETE ON rule_management_revisions
                    FOR EACH ROW EXECUTE FUNCTION rule_management_reject_revision_change()
                """))
        else:
            # Exercise database-level immutability in isolated SQLite too.
            for operation in ("UPDATE", "DELETE"):
                connection.execute(text(f"""
                    CREATE TRIGGER IF NOT EXISTS rule_management_no_{operation.lower()}
                    BEFORE {operation} ON rule_management_revisions
                    BEGIN SELECT RAISE(ABORT, 'Rule revisions are append-only'); END
                """))
        with Session(bind=connection) as db:
            count = initialize(db)
            # Complete the Session transaction joined to the outer transaction.
            db.commit()
    return count


if __name__ == "__main__":
    print(f"Rule management provisioned: {migrate()} definitions; no task re-executed")
