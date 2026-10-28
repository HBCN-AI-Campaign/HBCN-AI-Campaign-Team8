"""Offline seed regressions; all records live in an isolated in-memory database."""
import contextlib
import io
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base
from app.seed import seed


class AccountInitializationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)

    def initialize(self):
        with patch("app.seed.engine", self.engine), patch("app.seed.SessionLocal", self.sessions), contextlib.redirect_stdout(io.StringIO()):
            seed()

    def test_initialization_creates_accounts_without_business_records(self):
        self.initialize()
        self.initialize()
        with self.sessions() as db:
            self.assertEqual({u.username for u in db.query(models.User)}, {"operator", "reviewer"})
            for model in (models.Customer, models.ReviewTask, models.Document, models.CheckResult):
                self.assertEqual(db.query(model).count(), 0, model.__name__)

    def test_existing_task_without_results_is_preserved(self):
        with self.sessions() as db:
            task = models.ReviewTask(task_code="2026-0001", borrower="Existing material",
                                    drawdown_currency="USD", drawdown_amount=100,
                                    status=models.TaskStatus.PENDING)
            task.documents.append(models.Document(doc_code="FOL-existing",
                type_code=models.DocumentType.FACILITY_LETTER,
                fields={"borrower": "Existing material", "currency": "USD"}))
            db.add(task)
            db.commit()
        self.initialize()
        with self.sessions() as db:
            task = db.query(models.ReviewTask).one()
            self.assertEqual(task.borrower, "Existing material")
            self.assertEqual(task.documents[0].fields, {"borrower": "Existing material", "currency": "USD"})
            self.assertEqual(task.results, [])

    def test_existing_account_is_not_replaced(self):
        with self.sessions() as db:
            db.add(models.User(username="existing", display_name="Existing user",
                               hashed_password="existing-hash", role=models.Role.REVIEWER))
            db.commit()
        self.initialize()
        with self.sessions() as db:
            user = db.query(models.User).one()
            self.assertEqual((user.username, user.hashed_password), ("existing", "existing-hash"))


if __name__ == "__main__":
    unittest.main()
