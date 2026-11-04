"""Startup configuration must never silently replace PostgreSQL with SQLite."""
import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('serve_acceptance', Path(__file__).parents[1] / 'scripts/serve_business_review.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class DatabaseStartupTests(unittest.TestCase):
    def test_postgres_preserves_connection_and_search_path(self):
        value = 'postgresql+psycopg2://test@localhost/test?options=-csearch_path%3Disolated_business%2Cisolated_queue'
        with patch.dict(os.environ, {'DATABASE_URL': value}, clear=True):
            launcher.configure_database('postgres', Path('isolated-data'))
            self.assertEqual(os.environ['DATABASE_URL'], value)

    def test_postgres_requires_postgres_without_fallback(self):
        for value in ['', 'sqlite:///existing.db', 'not a URL']:
            with self.subTest(value=value), patch.dict(os.environ, {'DATABASE_URL': value}, clear=True):
                with self.assertRaisesRegex(ValueError, 'no SQLite fallback'):
                    launcher.configure_database('postgres', Path('isolated-data'))
                self.assertEqual(os.environ['DATABASE_URL'], value)

    def test_explicit_sqlite_does_not_replace_existing_configuration(self):
        with patch.dict(os.environ, {'DATABASE_URL': 'postgresql://test@localhost/test'}, clear=True):
            with self.assertRaisesRegex(ValueError, 'not replaced'):
                launcher.configure_database('sqlite', Path('isolated-data'))
            self.assertEqual(os.environ['DATABASE_URL'], 'postgresql://test@localhost/test')

    def test_sqlite_only_uses_explicit_isolated_directory(self):
        with patch.dict(os.environ, {}, clear=True):
            launcher.configure_database('sqlite', Path('isolated-data'))
            self.assertEqual(os.environ['DATABASE_URL'], 'sqlite:///isolated-data/acceptance.db')
            self.assertEqual(os.environ['BUSINESS_EXECUTION_MODE'], 'isolated_test')


if __name__ == '__main__':
    unittest.main()
