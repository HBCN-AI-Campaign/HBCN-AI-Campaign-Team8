"""Offline regressions: runtime must never substitute bundled demonstration PDFs."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.business_review.adapter import document_path, document_sha256
from app.business_review.service import _pdf_content_fingerprint
from app.main import app
from app.parse_agent import parse_files
from app.parsing.contracts import ParseError


class RuntimeOriginalsOnlyTests(unittest.TestCase):
    def test_bundled_pdf_is_not_a_web_route(self):
        # No lifespan or database writes; a missing route is independent of auth.
        with patch('app.main.Base.metadata.create_all') as create_tables:
            response = TestClient(app).get('/pdf/facility_letter.pdf')
            self.assertEqual(response.status_code, 404)
            create_tables.assert_not_called()

    def test_filename_only_does_not_invoke_parser_or_pick_a_sample(self):
        with patch('app.parse_agent.ParsingPipeline') as pipeline:
            for item in ('facility_letter.pdf', {'filename': 'facility_letter.pdf', 'pdf_url': 'facility_letter.pdf'}):
                with self.subTest(item=item), self.assertRaisesRegex(ParseError, 'FILE_CONTENT_REQUIRED'):
                    parse_files([item])
            pipeline.assert_not_called()

    def test_only_uploaded_originals_supply_hash_and_review_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / 'batch' / 'facility_letter.pdf'
            original.parent.mkdir()
            original.write_bytes(b'offline original fixture')
            digest = hashlib.sha256(original.read_bytes()).hexdigest()
            with patch('app.config.UPLOAD_DIR', root):
                uploaded = 'uploads/batch/facility_letter.pdf'
                self.assertEqual(document_path(uploaded), original.resolve())
                self.assertEqual(document_sha256(uploaded), digest)
                self.assertEqual(_pdf_content_fingerprint(uploaded), digest)
                for invalid in ('facility_letter.pdf', 'batch/facility_letter.pdf', 'uploads/../outside.pdf'):
                    with self.subTest(path=invalid):
                        self.assertIsNone(document_path(invalid))
                        self.assertIsNone(document_sha256(invalid))
                        self.assertEqual(_pdf_content_fingerprint(invalid), 'invalid-path')

    def test_uploaded_file_with_same_name_is_still_parsed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / 'batch' / 'facility_letter.pdf'
            original.parent.mkdir()
            original.write_bytes(b'offline original fixture')
            receipt = {'documents': [], 'errors': []}
            with patch('app.parse_agent.UPLOAD_DIR', root), patch('app.parse_agent.ParsingPipeline') as factory:
                pipeline = factory.return_value
                pipeline.parse.return_value = receipt
                result = parse_files([{'filename': original.name, 'pdf_url': 'uploads/batch/facility_letter.pdf'}])
                self.assertIs(result, receipt)
                self.assertEqual(pipeline.parse.call_args.args[0][0]['path'], str(original.resolve()))
                pipeline.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
