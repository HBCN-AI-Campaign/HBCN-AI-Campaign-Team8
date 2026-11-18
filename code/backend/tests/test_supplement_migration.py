"""Isolated SQLite upgrade copies; never connect to a configured business database."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, create_mock_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from app.database import Base
from app import models


class SupplementMigrationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.engine = create_engine('sqlite:///' + str(Path(self.folder.name) / 'upgrade.db'))
        self.addCleanup(self.engine.dispose)

    def upgrade(self):
        config = Config(str(Path(__file__).resolve().parents[1] / 'business-alembic.ini'))
        with self.engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, 'head')

    def old_database(self):
        with self.engine.begin() as connection:
            connection.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, display_name TEXT)'))
            connection.execute(text('CREATE TABLE review_tasks (id INTEGER PRIMARY KEY, task_code TEXT, drawdown_amount NUMERIC(18,2))'))
            connection.execute(text('CREATE TABLE documents (id INTEGER PRIMARY KEY, task_id INTEGER, pdf_file TEXT, fields JSON, field_sources JSON)'))
            # The complete migration chain also upgrades the pre-numbering
            # check table. Keep its historical values in the copied fixture.
            connection.execute(text('CREATE TABLE check_results (id INTEGER PRIMARY KEY, task_id INTEGER, rule_id TEXT, status TEXT)'))
            connection.execute(text("INSERT INTO check_results VALUES (21,7,'SYNTHETIC-RULE','PASS')"))
            for table in ('assistant_sessions', 'business_review_runs', 'field_verifications'):
                connection.execute(text(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, detail JSON)'))
                connection.execute(text(f"INSERT INTO {table} VALUES (1, :detail)"), {'detail': '{"synthetic":true,"unchanged":"audit"}'})
            connection.execute(text("INSERT INTO users VALUES (1, 'synthetic-operator', 'Synthetic Operator')"))
            connection.execute(text("INSERT INTO review_tasks VALUES (7, 'SYNTHETIC-7', 125.50)"))
            connection.execute(text('INSERT INTO documents VALUES (11,7,:pdf,:fields,:sources)'), {
                'pdf': 'uploads/synthetic/original.pdf',
                'fields': '{"amount":"125.50","_parsing":{"source_sha256":"synthetic-sha"}}',
                'sources': '{"amount":{"page":1,"bbox":[0.1,0.1,0.2,0.2]}}'})

    def snapshot(self):
        with self.engine.connect() as connection:
            return {table: list(connection.execute(text('SELECT '+columns+' FROM '+table))) for table, columns in (
                ('users', 'id,username'), ('review_tasks', 'id,task_code,drawdown_amount'),
                ('documents', 'id,task_id,pdf_file,fields,field_sources'),
                ('check_results', 'id,task_id,rule_id,status'),
                ('assistant_sessions', '*'), ('business_review_runs', '*'), ('field_verifications', '*'))}

    def test_upgrade_preserves_history_adds_nullable_reference_and_unique_sequence(self):
        self.old_database()
        before = self.snapshot()
        self.upgrade(); self.upgrade()
        self.assertEqual(before, self.snapshot())
        schema = inspect(self.engine)
        column = next(c for c in schema.get_columns('documents') if c['name'] == 'supplement_id')
        self.assertTrue(column['nullable'])
        self.assertTrue(any(fk['referred_table'] == 't_supplement' for fk in schema.get_foreign_keys('documents')))
        self.assertIn('ix_documents_supplement_id', {i['name'] for i in schema.get_indexes('documents')})
        self.assertIn('assistant_rag_public_submissions', schema.get_table_names())
        self.assertIn('ix_rag_public_submission_status', {
            i['name'] for i in schema.get_indexes('assistant_rag_public_submissions')})
        self.assertIn('assistant_skill_publications', schema.get_table_names())
        self.assertIn('ix_skill_publication_status', {
            i['name'] for i in schema.get_indexes('assistant_skill_publications')})
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text('SELECT rule_no,sub_no FROM check_results WHERE id=21')).one(), (0, 0))
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO t_supplement (task_id,seq,supplement_type,status,create_time) VALUES (7,1,'file','supplied',CURRENT_TIMESTAMP)"))
        with self.assertRaises(IntegrityError), self.engine.begin() as connection:
            connection.execute(text("INSERT INTO t_supplement (task_id,seq,supplement_type,status,create_time) VALUES (7,1,'file','supplied',CURRENT_TIMESTAMP)"))

    def test_fresh_schema_is_compatible_and_uses_separate_version_table(self):
        Base.metadata.create_all(self.engine)
        self.upgrade()
        config = Config(str(Path(__file__).resolve().parents[1] / 'business-alembic.ini'))
        expected_head = ScriptDirectory.from_config(config).get_current_head()
        self.assertEqual(expected_head, '009_public_skill_publications')
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text('SELECT version_num FROM business_alembic_version')).scalar(), expected_head)
        self.assertNotIn('assistant_alembic_version', inspect(self.engine).get_table_names())

    def test_interrupted_upgrade_preserves_originals_and_can_be_resumed(self):
        self.old_database()
        before = self.snapshot()
        def interrupt(connection, cursor, statement, parameters, context, many):
            if statement.startswith('ALTER TABLE documents'):
                raise RuntimeError('synthetic migration interruption')
        event.listen(self.engine, 'before_cursor_execute', interrupt)
        try:
            with self.assertRaises(RuntimeError): self.upgrade()
        finally:
            event.remove(self.engine, 'before_cursor_execute', interrupt)
        self.assertEqual(before, self.snapshot())
        self.upgrade()
        self.assertEqual(before, self.snapshot())

    def test_postgresql_migration_compiles_only_additive_ddl_without_a_server(self):
        import importlib.util
        from unittest.mock import Mock
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        path = Path(__file__).resolve().parents[1] / 'business_migrations/versions/001_supplement_batches.py'
        spec = importlib.util.spec_from_file_location('synthetic_business_migration', path)
        revision = importlib.util.module_from_spec(spec); spec.loader.exec_module(revision)
        statements = []
        engine = create_mock_engine('postgresql://', lambda sql, *a, **k: statements.append(str(sql.compile(dialect=engine.dialect))))
        schema = Mock()
        schema.get_table_names.return_value = ['users', 'review_tasks', 'documents']
        schema.get_columns.return_value = [{'name': 'id'}, {'name': 'fields'}]
        schema.get_indexes.return_value = []
        with patch.object(revision.sa, 'inspect', return_value=schema), Operations.context(MigrationContext.configure(engine.connect())):
            revision.upgrade()
        sql = '\n'.join(statements)
        self.assertIn('CREATE TABLE t_supplement', sql)
        self.assertIn('UNIQUE (task_id, seq)', sql)
        self.assertIn('ALTER TABLE documents ADD COLUMN supplement_id INTEGER REFERENCES t_supplement(id)', sql)
        self.assertNotIn('DROP ', sql)
