"""ASGI namespace/thread isolation plus transactional visibility, no live PG/model."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Boolean, Column, create_engine, DateTime, Integer, JSON, MetaData, select, String, Table

from app.config import settings
from app.personal_namespace import PersonalNamespaceBoundary, current_namespace, namespace_schema, NAMESPACE_CONTRACT
from app.document_store import DocumentStore, DocumentConflict
from app.postgres_engine import get_postgres_engine

A, B = "u_" + "a" * 32, "u_" + "b" * 32


class NamespaceBoundaryTests(unittest.TestCase):
    def setUp(self):
        for key, value in [("RAG_PERSONAL_NAMESPACES_ENABLED", True), ("RAG_ENGINE", "postgres"),
                           ("SERVICE_TOKEN", "test-server-token")]:
            p = patch.object(settings, key, value)
            p.start()
            self.addCleanup(p.stop)
        application = FastAPI()
        application.add_middleware(PersonalNamespaceBoundary)
        @application.get("/probe")
        def probe():
            ns = current_namespace.get()
            return {"namespace": ns, "schema": namespace_schema(ns) if ns else None}
        self.client = TestClient(application)
        self.addCleanup(self.client.close)

    def headers(self, namespace):
        return {"X-RAG-Namespace": namespace, "Authorization": "Bearer test-server-token"}

    def test_parallel_threadpool_requests_keep_their_own_namespace(self):
        def read(namespace):
            result = self.client.get("/probe", headers=self.headers(namespace))
            self.assertEqual(result.headers["X-RAG-Namespace"], namespace)
            self.assertEqual(result.headers["X-RAG-Namespace-Contract"], NAMESPACE_CONTRACT)
            return result.json()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(read, [A, B] * 8))
        self.assertEqual([r["namespace"] for r in results], [A, B] * 8)
        self.assertNotEqual(results[0]["schema"], results[1]["schema"])
        self.assertIsNone(self.client.get("/probe").json()["namespace"])
        self.assertIsNone(current_namespace.get())

    def test_untrusted_disabled_and_invalid_namespaces_are_rejected(self):
        self.assertEqual(self.client.get("/probe", headers={"X-RAG-Namespace": A}).status_code, 401)
        self.assertEqual(self.client.get("/probe", headers=self.headers("public;DROP SCHEMA")).status_code, 422)
        with patch.object(settings, "RAG_PERSONAL_NAMESPACES_ENABLED", False):
            self.assertEqual(self.client.get("/probe", headers=self.headers(A)).status_code, 503)
        with patch.object(settings, "RAG_ENGINE", "local"):
            self.assertEqual(self.client.get("/probe", headers=self.headers(A)).status_code, 503)

    def test_personal_instance_has_no_shared_engine_fallback(self):
        with self.assertRaisesRegex(Exception, "隔离标识"), patch("app.postgres_engine._scoped_engine") as factory:
            get_postgres_engine()
        factory.assert_not_called()

    def test_factory_uses_namespace_and_originals_stay_in_the_same_partition(self):
        with tempfile.TemporaryDirectory() as folder:
            for namespace in (A, B):
                token = current_namespace.set(namespace)
                try:
                    with patch("app.postgres_engine._scoped_engine") as factory:
                        get_postgres_engine()
                        factory.assert_called_once_with(namespace)
                    store = DocumentStore.__new__(DocumentStore)
                    store.root = Path(folder) / namespace_schema(namespace)
                    path = store.original_path("11111111-1111-4111-8111-111111111111")
                    self.assertTrue(path.is_relative_to(store.root))
                finally:
                    current_namespace.reset(token)


class VisibilityTransactionTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        metadata = MetaData()
        table = Table("documents", metadata, Column("id", String, primary_key=True), Column("sha256", String),
                      Column("state", String), Column("provenance", JSON), Column("events", JSON), Column("updated_at", DateTime))
        self.chunks = Table("chunks", metadata, Column("id", Integer, primary_key=True),
                            Column("document_id", String), Column("searchable", Boolean))
        metadata.create_all(self.engine)
        self.store = DocumentStore.__new__(DocumentStore)
        self.store.engine, self.store.table = self.engine, table
        with self.engine.begin() as c:
            c.execute(table.insert().values(id="doc", sha256="a" * 64, state="ready", provenance={"quality_report": {"marker": "keep"}},
                                           events=[], updated_at=datetime.now(timezone.utc)))
            c.execute(self.chunks.insert().values(id=1, document_id="doc", searchable=True))

    def test_disable_and_reenable_reuses_existing_chunks_and_keeps_quality_audit(self):
        for enabled in (False, True):
            row = self.store.set_retrieval("doc", self.chunks, enabled=enabled, expected_sha256="a" * 64, actor=A)
            self.assertEqual(row["provenance"]["retrieval_enabled"], enabled)
            self.assertEqual(row["provenance"]["quality_report"], {"marker": "keep"})
            self.assertEqual(row["state"], "ready")
            self.assertEqual(row["events"][-1]["actor"], A)
            with self.engine.connect() as c:
                self.assertEqual(c.execute(select(self.chunks.c.searchable)).scalar_one(), enabled)
                self.assertEqual(c.execute(select(self.chunks.c.id)).scalar_one(), 1)

    def test_stale_digest_and_processing_state_make_no_visibility_changes(self):
        with self.assertRaises(DocumentConflict):
            self.store.set_retrieval("doc", self.chunks, enabled=False, expected_sha256="b" * 64, actor=A)
        with self.engine.begin() as c:
            c.execute(self.store.table.update().values(state="processing"))
        with self.assertRaises(DocumentConflict):
            self.store.set_retrieval("doc", self.chunks, enabled=False, expected_sha256="a" * 64, actor=A)
        with self.engine.connect() as c:
            self.assertTrue(c.execute(select(self.chunks.c.searchable)).scalar_one())
        with self.assertRaises(LookupError):
            self.store.set_retrieval("foreign-doc", self.chunks, enabled=False, expected_sha256="a" * 64, actor=B)


if __name__ == "__main__":
    unittest.main()
