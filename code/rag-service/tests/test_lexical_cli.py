"""Operator target selection and read-only inspection must precede mutations."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from app.config import settings
from app.database import ResourceError
from app.lexical_index import existing_chunks, main


class LexicalCommandTests(unittest.TestCase):
    def test_missing_apply_target_or_invalid_identifier_never_opens_database(self):
        for argv in (["lexical", "--apply"], ["lexical", "--apply", "--schema", "public;DROP"],
                     ["lexical", "--status", "--schema", "Other.Schema"]):
            with self.subTest(argv=argv), patch("sys.argv", argv), patch("app.database.sql_engine") as db, \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main()
            self.assertEqual(error.exception.code, 2)
            db.assert_not_called()

    def test_status_does_not_apply_or_initialize_vector_engine_and_keeps_configuration(self):
        stream = io.StringIO()
        report = {"schema": "rag_named_test", "lexical_derivative_ready": False}
        original_mode, original_schema = settings.RAG_SEARCH_MODE, settings.RAG_DATABASE_SCHEMA
        with patch("sys.argv", ["lexical", "--status", "--schema", "rag_named_test"]), \
                patch("app.database.sql_engine", return_value=Mock()) as db, \
                patch("app.lexical_index.existing_chunks") as chunks, \
                patch("app.lexical_index.lexical_status", return_value=report), \
                patch("app.lexical_index.backfill") as write, \
                patch("app.postgres_engine.PostgresEngine") as vector, redirect_stdout(stream):
            main()
        self.assertEqual(json.loads(stream.getvalue()), {"action": "status", **report})
        self.assertEqual(chunks.call_args.kwargs["schema"], "rag_named_test")
        write.assert_not_called()
        vector.assert_not_called()
        self.assertEqual((settings.RAG_SEARCH_MODE, settings.RAG_DATABASE_SCHEMA), (original_mode, original_schema))

    def test_missing_source_table_is_not_created(self):
        db = Mock()
        with patch("app.lexical_index.inspect", return_value=Mock(has_table=Mock(return_value=False))):
            with self.assertRaisesRegex(ResourceError, "不会创建源表"):
                existing_chunks(db, schema="rag_named_test", table_name="chunks_v1")
        db.begin.assert_not_called()

    def test_apply_uses_named_existing_table_and_prints_target_before_write(self):
        stream = io.StringIO()
        db, source = Mock(), Mock()
        events = []
        def apply(engine, chunks):
            self.assertIn('"schema": "rag_named_test"', stream.getvalue())
            self.assertIs(engine, db)
            self.assertIs(chunks, source)
            events.append("apply")
            return 4
        with patch("sys.argv", ["lexical", "--apply", "--schema", "rag_named_test"]), \
                patch("app.database.sql_engine", return_value=db), \
                patch("app.lexical_index.existing_chunks", return_value=source), \
                patch("app.lexical_index.lexical_status", side_effect=[{"schema": "rag_named_test"}, {"schema": "rag_named_test", "lexical_derivative_ready": True}]), \
                patch("app.lexical_index.backfill", side_effect=apply), \
                patch("app.postgres_engine.PostgresEngine") as vector, redirect_stdout(stream):
            main()
        self.assertEqual(events, ["apply"])
        self.assertEqual([json.loads(line)["action"] for line in stream.getvalue().splitlines()], ["preflight", "applied"])
        vector.assert_not_called()
