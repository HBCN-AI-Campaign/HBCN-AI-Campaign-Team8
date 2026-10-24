import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from app.config import settings
from app.storage_audit import FORMAT, main, original_inventory, summary


class StorageAuditTests(unittest.TestCase):
    def fixture(self, root, content=b"Synthetic USD 5000", state="ready"):
        document_id = str(uuid.uuid4())
        source = root / "originals" / document_id / "original"
        source.parent.mkdir(parents=True)
        source.write_bytes(content)
        return {"id": document_id, "sha256": hashlib.sha256(content).hexdigest(),
                "size_bytes": len(content), "state": state}, source

    def test_pending_and_withdrawn_originals_are_retained_and_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [self.fixture(root, state=state)[0] for state in ["ready", "quality_review", "withdrawn"]]
            files, problems = original_inventory(root, rows)
            self.assertFalse(problems)
            self.assertEqual({item["state"] for item in files}, {"ready", "quality_review", "withdrawn"})
            self.assertEqual(len(files), 3)

    def test_missing_and_same_size_tampered_files_are_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing, path = self.fixture(root)
            path.unlink()
            changed, path = self.fixture(root, b"5000 USD")
            path.write_bytes(b"9000 USD")
            oversized, path = self.fixture(root, b"5000 USD")
            path.write_bytes(b"50000 USD")
            _, problems = original_inventory(root, [missing, changed, oversized])
            self.assertEqual(problems["missing_original"], 1)
            self.assertEqual(problems["original_sha256_mismatch"], 2)
            self.assertEqual(problems["original_size_mismatch"], 1)

    def test_invalid_ids_directories_and_symlinks_are_never_read_as_originals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            row, source = self.fixture(root)
            source.unlink()
            source.mkdir()
            _, problems = original_inventory(root, [row, {**row, "id": "../outside"}])
            self.assertEqual(problems, {"invalid_document_identity": 1, "unsafe_original": 1})
            source.rmdir()
            outside = root / "outside"
            outside.write_bytes(b"Synthetic USD 5000")
            try:
                source.symlink_to(outside)
            except OSError:
                return  # Windows may not grant symlink creation; Linux is tested live.
            files, problems = original_inventory(root, [row])
            self.assertFalse(files)
            self.assertEqual(problems, {"unsafe_original": 1})

    def test_expected_snapshot_changes_and_empty_inventory_are_not_false_successes(self):
        inventory = {"format": FORMAT, "schema": "synthetic", "vector_table": "chunks_v1",
                     "tables": {"documents": {"rows": 0}}, "state_counts": {}, "originals": []}
        self.assertIsNone(summary(inventory, {})["expected_inventory_matches"])
        self.assertEqual(summary(inventory, {}, inventory)["status"], "passed")
        self.assertEqual(summary(inventory, {}, {**inventory, "state_counts": {"ready": 1}})["status"], "failed")
        self.assertEqual(summary(inventory, {"unfinished_ingestion": 1}, inventory)["status"], "failed")

    def test_cli_rejects_wrong_target_without_connecting_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory, patch("app.storage_audit.sql_engine") as engine:
            root = Path(directory)
            existing = root / "inventory.json"
            existing.write_text("do not replace", encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(["--schema", settings.RAG_DATABASE_SCHEMA + "_wrong", "--data-dir", str(root)])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(["--schema", settings.RAG_DATABASE_SCHEMA, "--data-dir", str(root),
                      "--write-inventory", str(existing)])
            engine.assert_not_called()
            self.assertEqual(existing.read_text(encoding="utf-8"), "do not replace")

    def test_cli_failure_does_not_write_inventory_or_reveal_driver_details(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "new.json"
            inventory = {"format": FORMAT, "tables": {}, "state_counts": {"ready": 1}, "originals": []}
            with patch("app.storage_audit.sql_engine"), patch("app.storage_audit.collect_inventory", return_value=(inventory, {"missing_original": 1})):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    code = main(["--schema", settings.RAG_DATABASE_SCHEMA, "--data-dir", str(root),
                                 "--write-inventory", str(target)])
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(output.getvalue())["status"], "failed")
                self.assertFalse(target.exists())
            with patch("app.storage_audit.sql_engine", side_effect=RuntimeError("SYNTHETIC-PRIVATE-DSN")):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(["--schema", settings.RAG_DATABASE_SCHEMA, "--data-dir", str(root)]), 2)
                self.assertNotIn("SYNTHETIC-PRIVATE-DSN", output.getvalue())


if __name__ == "__main__":
    unittest.main()
