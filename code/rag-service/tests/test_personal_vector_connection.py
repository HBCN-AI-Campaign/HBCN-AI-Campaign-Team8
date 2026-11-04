"""Personal pgvector visibility must not change shared-instance connections."""
import unittest
from unittest.mock import patch

from sqlalchemy import make_url

from app.config import settings
from app.postgres_engine import vector_connection_pool
from app.database import sql_engine


class PersonalVectorConnectionTests(unittest.TestCase):
    def test_sync_pool_also_resolves_public_vector_only_for_personal_instances(self):
        self.addCleanup(sql_engine.cache_clear)
        for personal in (True, False):
            sql_engine.cache_clear()
            with patch.object(settings, "RAG_PERSONAL_NAMESPACES_ENABLED", personal), \
                    patch("app.database.database_url"), \
                    patch("app.database.create_engine") as create:
                sql_engine()
            self.assertEqual(create.call_args.kwargs["connect_args"],
                {"options": "-csearch_path=pg_catalog,public"} if personal else {})

    def test_personal_pool_resolves_public_extension_without_changing_database_defaults(self):
        self._check(True)

    def test_shared_pool_keeps_existing_connection_settings(self):
        self._check(False)

    def _check(self, personal):
        vector_connection_pool.cache_clear()
        self.addCleanup(vector_connection_pool.cache_clear)
        url = make_url("postgresql://fixture@localhost/fixture?sslmode=disable&connect_timeout=7")
        with patch.object(settings, "RAG_PERSONAL_NAMESPACES_ENABLED", personal), \
                patch("app.postgres_engine.database_url", return_value=url), \
                patch("app.postgres_engine.PGEngine.from_connection_string") as create:
            vector_connection_pool()
        args = create.call_args.kwargs
        self.assertEqual(args["pool_size"], 1 if personal else 3)
        self.assertEqual(args["connect_args"]["timeout"], 7)
        self.assertFalse(args["connect_args"]["ssl"])
        if personal:
            self.assertEqual(args["connect_args"]["server_settings"], {"search_path": "pg_catalog, public"})
        else:
            self.assertNotIn("server_settings", args["connect_args"])
