"""Explicit module provisioning; never called by API import or request."""
from sqlalchemy import text, inspect
from sqlalchemy.orm import Session

from ..config import settings
from ..database import engine
from .models import TABLES
from .service import initialize


def extend_document_types(connection):
    """Extend the actual existing document enum, respecting its own schema."""
    from ..models import DocumentType
    if connection.dialect.name!='postgresql':return
    row=connection.execute(text("""SELECT tn.nspname AS schema_name,t.typname AS type_name
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        JOIN pg_namespace cn ON cn.oid=c.relnamespace
        JOIN pg_type t ON t.oid=a.atttypid JOIN pg_namespace tn ON tn.oid=t.typnamespace
        WHERE cn.nspname=current_schema() AND c.relname='documents'
        AND a.attname='type_code' AND t.typtype='e'""")).mappings().first()
    if row is None:return
    quote=connection.dialect.identifier_preparer.quote_identifier
    qualified=quote(row['schema_name'])+'.'+quote(row['type_name'])
    for kind in DocumentType:
        # Enum values originate from repository constants, not requests.
        value=kind.name.replace("'","''")
        connection.execute(text(f"ALTER TYPE {qualified} ADD VALUE IF NOT EXISTS '{value}'"))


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
            extend_document_types(connection)
        for table in TABLES:
            table.create(connection, checkfirst=True)
        columns = {column['name'] for column in inspect(connection).get_columns('rule_management_heads')}
        if 'rule_set_id' not in columns:
            connection.execute(text("ALTER TABLE rule_management_heads ADD COLUMN rule_set_id VARCHAR(64) NOT NULL DEFAULT 'disbursement'"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_rule_management_heads_rule_set_id ON rule_management_heads (rule_set_id)"))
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
