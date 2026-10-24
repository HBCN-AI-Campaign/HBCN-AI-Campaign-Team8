"""Real PG recovery state/audit checks, no provider calls or existing schemas."""
import os
import tempfile
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy.schema import DropSchema

from app.config import settings
from app.database import sql_engine
from app.document_store import DocumentStore


@unittest.skipUnless(os.environ.get('HBCN_TEST_POSTGRES') == '1', 'opt-in isolated PostgreSQL recovery test')
class IngestionRecoveryTests(unittest.TestCase):
    def test_recovery_only_fails_unfinished_jobs_once_and_preserves_source_snapshots(self):
        schema = 'rag_recovery_test_' + uuid.uuid4().hex
        database = sql_engine()
        try:
            with tempfile.TemporaryDirectory() as folder, patch.object(settings, 'RAG_DATA_DIR', folder):
                store = DocumentStore(engine=database, schema=schema)
                before = {}
                for state in ('queued', 'processing', 'quality_review', 'withdrawn', 'ready', 'failed'):
                    row, created = store.create(state+'.txt', 'project_design', ('SYNTHETIC USD 5000 '+state).encode(), 'text/plain')
                    self.assertTrue(created)
                    # Only recovery is under test; these rows do not claim valid published indexes.
                    store.set_stage(row['id'], state, 'synthetic checkpoint', state=state,
                                    pages=[{'page': None, 'text': 'USD 5000'}], provenance={'checkpoint': state})
                    before[state] = store.get(row['id'])
                self.assertEqual(store.recover_interrupted(), 2)
                for state, old in before.items():
                    current = store.get(old['id'])
                    if state in {'queued', 'processing'}:
                        self.assertEqual((current['state'], current['stage'], current['chunk_count']), ('failed', 'interrupted', 0))
                        self.assertEqual(current['events'][:-1], old['events'])
                        self.assertEqual(current['events'][-1]['stage'], 'interrupted')
                        for field in ('sha256', 'pages', 'provenance', 'created_at'):
                            self.assertEqual(current[field], old[field])
                    else:
                        self.assertEqual(current, old)
                    self.assertEqual(store.original_path(old['id']).read_bytes(), ('SYNTHETIC USD 5000 '+state).encode())
                snapshots = store.list()
                self.assertEqual(store.recover_interrupted(), 0)
                self.assertEqual(store.list(), snapshots)
        finally:
            with database.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True, if_exists=True))
