"""Failed preparation and same-receipt recovery, without OCR or model calls."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from app.parsing import jobs


class ParsingJobDiagnosticsTests(unittest.TestCase):
    def execute(self, run, pipeline):
        writes = []
        with patch.object(jobs, "ParsingPipeline", return_value=pipeline), \
                patch.object(jobs, "_write", side_effect=lambda value: writes.append(deepcopy(value))), \
                patch.object(jobs, "_CAPACITY") as capacity:
            jobs._execute(run, [{"filename": "set8-payment.pdf"}])
        capacity.release.assert_called_once()
        pipeline.close.assert_called_once()
        return writes

    def test_preparation_failure_has_safe_dependency_detail(self):
        pipeline = Mock()
        pipeline.parse.side_effect = ModuleNotFoundError("private exception body", name="pdfplumber")
        run = {"id": "a" * 32, "state": "queued", "result": None}
        writes = self.execute(run, pipeline)
        self.assertEqual(writes[-1]["state"], "failed")
        self.assertEqual(writes[-1]["error"], "PARSING_FAILED")
        self.assertEqual(writes[-1]["error_detail"], "missing_dependency:pdfplumber")
        self.assertNotIn("private exception body", str(writes))

    def test_same_run_success_clears_failed_attempt_state(self):
        pipeline = Mock()
        pipeline.parse.return_value = {"documents": [{"doc_code": "PAYMENT-01"}]}
        run = {"id": "b" * 32, "state": "failed", "result": None,
               "error": "PARSING_FAILED", "error_detail": "missing_dependency:pdfplumber"}
        writes = self.execute(run, pipeline)
        self.assertEqual(writes[-1]["state"], "completed")
        self.assertIsNone(writes[-1]["error"])
        self.assertIsNone(writes[-1]["error_detail"])
        self.assertEqual(writes[-1]["result"]["parse_run_id"], run["id"])
        pipeline.parse.assert_called_once_with([{"filename": "set8-payment.pdf"}], run_id=run["id"])


if __name__ == "__main__":
    unittest.main()
