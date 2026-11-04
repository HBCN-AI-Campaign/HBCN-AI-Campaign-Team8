"""Retry reuses completed embedding batches; all provider outputs are synthetic."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.config import settings
from app.embedding import EmbeddingError
from app.postgres_engine import BailianEmbeddings


class PersonalEmbeddingCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.embedding = BailianEmbeddings(self.root)
        p = patch.object(settings, "EMBEDDING_DIMENSIONS", 2)
        p.start()
        self.addCleanup(p.stop)

    def test_duplicate_chunks_reuse_cache_and_model_change_invalidates(self):
        with patch("app.postgres_engine.EmbeddingClient") as client:
            client.return_value.embed.side_effect = lambda values: [[0.1, 0.2] for _ in values]
            self.assertEqual(self.embedding.embed_documents(["private A", "private A"]), [[0.1, 0.2]] * 2)
            self.embedding.embed_documents(["private A"])
            self.assertEqual(client.return_value.embed.call_count, 1)
            self.assertEqual(client.return_value.embed.call_args.args[0], ["private A"])
            with patch.object(settings, "EMBEDDING_MODEL", "synthetic-other-model"):
                self.embedding.embed_documents(["private A"])
            self.assertEqual(client.return_value.embed.call_count, 2)
        self.assertTrue(all("private A" not in file.read_text() for file in self.root.glob("*.json")))

    def test_long_windows_cache_paths_persist_and_reuse_vectors(self):
        embedding = BailianEmbeddings(self.root / ("a" * 80) / ("b" * 80) / ("c" * 80))
        try:
            with patch("app.postgres_engine.EmbeddingClient") as client:
                client.return_value.embed.return_value = [[0.1, 0.2]]
                self.assertEqual(embedding.embed_documents(["long path source"]), [[0.1, 0.2]])
                self.assertEqual(embedding.embed_documents(["long path source"]), [[0.1, 0.2]])
                self.assertEqual(client.return_value.embed.call_count, 1)
            self.assertEqual(len(list(embedding.cache_dir.glob("*.json"))), 1)
        finally:
            for file in embedding.cache_dir.glob("*"):
                file.unlink()
            for directory in (embedding.cache_dir, embedding.cache_dir.parent, embedding.cache_dir.parent.parent):
                directory.rmdir()

    def test_retry_only_embeds_the_failed_batch_and_keeps_completed_batches(self):
        texts = [f"text-{index}" for index in range(21)]
        with patch("app.postgres_engine.EmbeddingClient") as client:
            client.return_value.embed.side_effect = [[[0.1, 0.2]] * 20, EmbeddingError("synthetic interruption")]
            with self.assertRaises(EmbeddingError):
                self.embedding.embed_documents(texts)
        self.assertEqual(len(list(self.root.glob("*.json"))), 20)
        with patch("app.postgres_engine.EmbeddingClient") as client:
            client.return_value.embed.return_value = [[0.3, 0.4]]
            result = self.embedding.embed_documents(texts)
            self.assertEqual(client.return_value.embed.call_args.args[0], ["text-20"])
            self.assertEqual(result[-1], [0.3, 0.4])

    def test_corrupt_cache_is_replaced_and_invalid_provider_vectors_are_not_saved(self):
        with patch("app.postgres_engine.EmbeddingClient") as client:
            client.return_value.embed.return_value = [[0.1, 0.2]]
            self.embedding.embed_documents(["text"])
        next(self.root.glob("*.json")).write_text("[NaN, 0.2]")
        with patch("app.postgres_engine.EmbeddingClient") as client:
            client.return_value.embed.return_value = [[float("nan"), 0.2]]
            with self.assertRaises(EmbeddingError):
                self.embedding.embed_documents(["text"])
            client.return_value.embed.return_value = [[0.2, 0.3]]
            self.assertEqual(self.embedding.embed_documents(["text"]), [[0.2, 0.3]])


if __name__ == "__main__":
    unittest.main()
