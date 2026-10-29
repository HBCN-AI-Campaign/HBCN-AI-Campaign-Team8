"""Exercise main's business changes alongside lfc's assistant in the real app."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import Base, get_db
from app.main import app
from app.schemas import ParsedDocument
from app.security import create_access_token


class MainLfcIntegrationTests(unittest.TestCase):
    def setUp(self):
        # Receipts belong outside the repo: parser_data/runs holds real material evidence.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.default_runs_dir = os.environ.get("PARSER_RUNS_DIR")
        os.environ["PARSER_RUNS_DIR"] = str(Path(self.tmp.name) / "runs")
        self.addCleanup(self.restore_runs_dir)
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add_all([
                models.User(username="merge-operator", display_name="Operator",
                            hashed_password="unused", role=models.Role.OPERATOR),
                models.User(username="merge-reviewer", display_name="Reviewer",
                            hashed_password="unused", role=models.Role.REVIEWER),
                models.Customer(customer_no="C0001", name="Integration Customer"),
            ])
            db.commit()

        def isolated_db():
            with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = isolated_db
        self.engine_patch = patch("app.main.engine", self.engine)
        self.engine_patch.start()
        receipt_sessions = patch('app.parsing.jobs._sessions', return_value=self.sessions)
        receipt_sessions.start()
        self.addCleanup(receipt_sessions.stop)
        self.client = TestClient(app)
        self.client.__enter__()
        self.operator = {"Authorization": "Bearer " + create_access_token("merge-operator", "operator")}
        self.reviewer = {"Authorization": "Bearer " + create_access_token("merge-reviewer", "reviewer")}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.engine_patch.stop()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def restore_runs_dir(self):
        if self.default_runs_dir is None:
            os.environ.pop("PARSER_RUNS_DIR", None)
        else:
            os.environ["PARSER_RUNS_DIR"] = self.default_runs_dir

    def create_task(self):
        response = self.client.post("/api/tasks", headers=self.operator, json={
            "customer_no": "C0001", "borrower": "Integration Customer",
            "drawdown_currency": "USD", "drawdown_amount": 100,
            "documents": [{"doc_code": "F1", "type_code": "FACILITY_LETTER",
                           "fields": {"currency": "USD"}}],
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["customer_no"], "C0001")
        self.assertEqual(response.json()["status"], "pending")
        return response.json()["task_code"]

    def test_customer_task_review_and_assistant_share_the_app(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/docs").status_code, 200)
        customers = self.client.get("/api/customers?q=C0001", headers=self.operator)
        self.assertEqual(customers.status_code, 200)
        self.assertEqual(customers.json()[0]["name"], "Integration Customer")
        task_code = self.create_task()
        started = self.client.post(f"/api/tasks/{task_code}/business-review/run", headers=self.reviewer)
        self.assertEqual(started.status_code, 200, started.text)
        detail = self.client.get(f"/api/tasks/{task_code}", headers=self.reviewer)
        self.assertEqual(detail.json()["status"], "to_recheck")
        session = self.client.post("/api/assistant/sessions", headers=self.reviewer,
                                   json={"title": "Merged review", "task_code": task_code})
        self.assertEqual(session.status_code, 201, session.text)
        self.assertEqual(session.json()["task_code"], task_code)
        dashboard = self.client.get("/api/tasks/dashboard", headers=self.reviewer)
        self.assertEqual(dashboard.json()["to_recheck"], 1)
        self.assertEqual(self.client.get("/api/assistant/sessions", headers=self.operator).status_code, 403)

    def test_legacy_playback_routes_are_not_registered(self):
        for path in ("/api/tasks/example/ai/start", "/api/tasks/example/ai/complete",
                     "/api/tasks/example/ai/resolve"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, headers=self.reviewer, json={}).status_code, 404)

    def test_seed_initializes_accounts_without_business_fixtures(self):
        from app.seed import seed

        with self.sessions() as db:
            db.query(models.User).delete()
            db.query(models.Customer).delete()
            db.commit()
        with patch("app.seed.engine", self.engine), patch("app.seed.SessionLocal", self.sessions), contextlib.redirect_stdout(io.StringIO()):
            seed()
        with self.sessions() as db:
            self.assertEqual(db.query(models.User).count(), 2)
            self.assertEqual(db.query(models.Customer).count(), 0)
            self.assertEqual(db.query(models.ReviewTask).count(), 0)
            self.assertEqual(db.query(models.Document).count(), 0)
            self.assertEqual(db.query(models.CheckResult).count(), 0)

    def test_field_edit_rechecks_without_losing_customer_or_status(self):
        task_code = self.create_task()
        detail = self.client.get(f"/api/tasks/{task_code}", headers=self.reviewer).json()
        doc_id = detail["documents"][0]["id"]
        changed = self.client.patch(f"/api/tasks/{task_code}/documents/{doc_id}/fields",
                                    headers=self.operator,
                                    json={"updates": [{"field_key": "currency", "value": "EUR"}]})
        self.assertEqual(changed.status_code, 200, changed.text)
        data = changed.json()
        self.assertEqual(data["documents"][0]["fields"]["currency"], "EUR")
        self.assertEqual(data["customer_no"], "C0001")
        self.assertEqual(data["status"], "pending")
        self.assertFalse(data["needs_recheck"])

    def test_legacy_sync_parse_route_keeps_response_contract(self):
        with tempfile.TemporaryDirectory(prefix="hbcn-merge-parse-") as temp:
            uploads = Path(temp) / "uploads"
            result = {
                "suggested_task_code": "2026-0001", "suggested_borrower": "Integration Customer",
                "suggested_currency": "USD", "suggested_amount": "1000.00",
                "documents": [{"doc_code": "FACILITY_LETTER-01", "type_code": "FACILITY_LETTER",
                    "type_label": "授信函", "source_filename": "facility_letter.pdf", "pdf_file": "uploads/original.pdf",
                    "fields": [{"key": "borrower", "label": "借款人", "value": "Integration Customer",
                        "kind": "text", "data_type": "text", "confidence": 0.0, "source": {"page": 1, "bbox": [.1,.2,.6,.3]},
                        "status": "accepted", "required": True, "issues": [], "candidates": [], "choices": []}],
                    "status": "needs_review", "issues": [], "page_count": 1}]
            }
            result["documents"][0]["page_diagnostics"] = [{
                "page": 1, "width": 1191, "height": 1684, "ocr_required": True,
                "ocr_status": "completed", "block_count": 68,
                "recognized_character_count": 1319, "valid_box_count": 68,
                "invalid_box_count": 0,
                "score_bins": {"lt_085": 0, "085_to_095": 12, "ge_095": 56},
                "error_codes": [],
            }]
            result["documents"][0]["field_diagnostics"] = [{
                "key": "amount", "data_type": "money", "status": "needs_review",
                "required": True, "value_present": False, "candidate_count": 1,
                "active_candidate_count": 1, "candidate_method_counts": {"ocr_semantic": 1},
                "candidate_issue_counts": {"RAW_VALUE_NOT_GROUNDED": 1},
                "regional_attempt_count": 0, "regional_attempt_status_counts": {},
                "regional_attempt_failure_counts": {},
                "field_issue_codes": ["RAW_VALUE_NOT_GROUNDED"],
                "source_page_present": False, "source_box_valid": False,
            }]
            with patch("app.routers.parsing.UPLOAD_DIR", uploads), patch(
                "app.routers.tasks.parse_files", return_value=result
            ) as parse:
                response = self.client.post("/api/tasks/parse", headers=self.operator,
                    files={"files": ("facility_letter.pdf", b"isolated OCR fixture", "application/pdf")})
                self.assertEqual(Path(parse.call_args.args[0][0]["path"]).read_bytes(), b"isolated OCR fixture")
        self.assertEqual(response.status_code, 200, response.text)
        parse.assert_called_once()
        data = response.json()
        self.assertEqual(data["suggested_amount"], "1000.00")
        self.assertEqual(data["suggested_borrower"], "Integration Customer")
        fields = {field["key"]: field for field in data["documents"][0]["fields"]}
        self.assertEqual(fields["borrower"]["value"], "Integration Customer")
        self.assertEqual(fields["borrower"]["source"]["page"], 1)
        self.assertTrue(data["documents"][0]["pdf_file"].startswith("uploads/"))
        self.assertTrue(data["parse_run_id"])
        from app.parsing.jobs import read_run
        with self.sessions() as db:
            owner = db.query(models.User).filter_by(username='merge-operator').one()
            receipt = read_run(data['parse_run_id'], owner.id)
        self.assertEqual(receipt['state'], 'completed')
        self.assertEqual(receipt['result']['suggested_amount'], '1000.00')
        diagnostic = data["documents"][0]["page_diagnostics"][0]
        self.assertEqual(diagnostic["block_count"], 68)
        self.assertEqual(diagnostic["valid_box_count"], 68)
        self.assertNotIn("text", diagnostic)
        self.assertNotIn("Integration Customer", str(diagnostic))
        field_diagnostic = data["documents"][0]["field_diagnostics"][0]
        self.assertEqual(field_diagnostic["key"], "amount")
        self.assertEqual(field_diagnostic["candidate_issue_counts"], {"RAW_VALUE_NOT_GROUNDED": 1})
        self.assertNotIn("value", field_diagnostic)
        self.assertNotIn("raw_value", field_diagnostic)
        self.assertNotIn("OCR body", str(field_diagnostic))

    def test_legacy_parsed_document_defaults_page_diagnostics(self):
        document = ParsedDocument.model_validate({
            "doc_code": "F1", "type_code": "FACILITY_LETTER", "type_label": "授信函",
            "source_filename": "facility.pdf", "fields": [],
        })
        self.assertEqual(document.page_diagnostics, [])
        self.assertEqual(document.field_diagnostics, [])
