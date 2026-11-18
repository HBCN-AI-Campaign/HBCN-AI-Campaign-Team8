"""Explicit schema migration and lossless, opt-in SQLite business data import."""
import argparse
from pathlib import Path
import sqlite3

from sqlalchemy import MetaData, create_engine, func, select, text

from .. import models  # register business tables
from .. import assistant_rag_submissions  # register Maker-to-shared-RAG approval records
from .. import review_model_settings  # register model choice
from .. import workbench_mail_models  # register shared mail/version/review tables
from ..config import settings
from ..database import Base, engine


def migrate(bind=engine):
    if bind.dialect.name != 'postgresql':
        raise RuntimeError('Production migration requires the isolated PostgreSQL target')
    from procrastinate.schema import SchemaManager
    from alembic import command
    from alembic.config import Config
    with bind.begin() as connection:
        if connection.execute(text('SELECT current_schema()')).scalar_one() != settings.BUSINESS_DATABASE_SCHEMA:
            raise RuntimeError('Provision the configured isolated schema before migrating')
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('hbcn_business_migration'))"))
        Base.metadata.create_all(bind=connection)
        config = Config(str(Path(__file__).resolve().parents[2] / 'business-alembic.ini'))
        config.attributes['connection'] = connection
        command.upgrade(config, 'head')
        if connection.execute(text("SELECT to_regclass('procrastinate_jobs')")).scalar_one() is None:
            # psycopg2 receives SQLAlchemy's parameter mapping even for this
            # multi-statement script; preserve literal PL/pgSQL percent signs.
            connection.exec_driver_sql(SchemaManager.get_schema().replace('%', '%%'))
        connection.execute(text('CREATE TABLE IF NOT EXISTS business_execution_schema_version '
                                '(version integer PRIMARY KEY, queue_version varchar(24) NOT NULL)'))
        connection.execute(text("INSERT INTO business_execution_schema_version VALUES (1, '3.10.0') ON CONFLICT DO NOTHING"))


def copy_sqlite(source_path, target=engine):
    """Copy actual records/IDs/amounts/audits atomically; never merge or overwrite."""
    source_path = Path(source_path).resolve(strict=True)
    if target.dialect.name != 'postgresql':
        raise RuntimeError('Data import requires the isolated PostgreSQL target')
    source = create_engine('sqlite://', creator=lambda: sqlite3.connect(
        f'file:{source_path.as_posix()}?mode=ro', uri=True))
    metadata = MetaData()
    metadata.reflect(bind=source)
    report = {}
    try:
        with source.connect() as old, target.begin() as new:
            for table in Base.metadata.sorted_tables:
                if table.name not in metadata.tables:
                    continue
                if new.scalar(select(func.count()).select_from(table)):
                    raise RuntimeError(f'Target table is not empty; refusing to overwrite: {table.name}')
                original = metadata.tables[table.name]
                columns = set(table.columns.keys()) & set(original.columns.keys())
                rows = [dict(row) for row in old.execute(select(original)).mappings()]
                if rows:
                    new.execute(table.insert(), [{key: row[key] for key in columns} for row in rows])
                count = new.scalar(select(func.count()).select_from(table))
                if count != len(rows):
                    raise RuntimeError(f'Data migration count mismatch: {table.name}')
                # Read back money through PostgreSQL Numeric, not binary float.
                for column in table.columns:
                    if column.name == 'drawdown_amount':
                        expected = {r['id']: r.get(column.name) for r in rows}
                        for identity, value in new.execute(select(table.c.id, column)):
                            if value != expected[identity]:
                                raise RuntimeError('Stored amount differs; data migration rolled back')
                    if column.primary_key and isinstance(column.type, (models.Integer,)):
                        sequence = new.execute(text('SELECT pg_get_serial_sequence(:table, :column)'),
                            {'table': table.name, 'column': column.name}).scalar_one()
                        if sequence:
                            maximum = new.scalar(select(func.max(column)))
                            if maximum is not None:
                                new.execute(text('SELECT setval(:sequence, :value, true)'),
                                    {'sequence': sequence, 'value': maximum})
                report[table.name] = count
        return report
    finally:
        source.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sqlite-source', help='Explicit read-only legacy business database to copy into an empty target')
    args = parser.parse_args()
    migrate()
    if args.sqlite_source:
        import json
        print(json.dumps({'copied_table_counts': copy_sqlite(args.sqlite_source)}, ensure_ascii=False))
    else:
        print('Business and Procrastinate schemas migrated; no business records generated')


if __name__ == '__main__':
    main()
