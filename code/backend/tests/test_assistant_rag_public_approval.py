"""Maker-to-Checker public RAG approval flow; provider calls are stubbed."""
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base, get_db
from app.models import Role
from app.routers import assistant_rag
from app.security import get_current_user

PERSONAL_ID = "11111111-1111-4111-8111-111111111111"
SHARED_ID = "22222222-2222-4222-8222-222222222222"
SUBMISSION_ID = "33333333-3333-4333-8333-333333333333"
CONTENT = b"sanction-list-example"
SHA = __import__("hashlib").sha256(CONTENT).hexdigest()


class PublicRagApprovalTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.db = self.Session()
        self.maker = models.User(username="maker", display_name="经办人", hashed_password="x", role=Role.OPERATOR)
        self.checker = models.User(username="checker", display_name="审核人", hashed_password="x", role=Role.REVIEWER)
        self.db.add_all([self.maker, self.checker]); self.db.commit()
        self.actor = self.checker
        app = FastAPI(); app.include_router(assistant_rag.router)
        app.dependency_overrides[get_current_user] = lambda: self.actor
        def db_session():
            yield self.db
        app.dependency_overrides[get_db] = db_session
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close(); self.db.close(); self.engine.dispose()

    def test_local_read_only_blocks_shared_changes_before_upstream_or_database(self):
        self.db.add(assistant_rag.PublicRagSubmission(id=SUBMISSION_ID, owner_id=self.maker.id,
            personal_document_id=PERSONAL_ID, content_sha256=SHA, title="原资料.pdf", scope="law",
            status="pending", events=[])); self.db.commit()
        with patch.object(assistant_rag.settings, "RAG_SHARED_READ_ONLY", True), \
             patch("app.routers.assistant_rag._request") as request:
            responses = [
                self.client.post(f"/api/assistant/v1/rag/documents/{PERSONAL_ID}/public-submission"),
                self.client.post(f"/api/assistant/v1/rag/public-submissions/{SUBMISSION_ID}/approve"),
                self.client.post(f"/api/assistant/v1/rag/public-submissions/{SUBMISSION_ID}/reject", json={"reason": "退回"}),
                self.client.request("DELETE", f"/api/assistant/v1/rag/library/documents/{SHARED_ID}", json={"expected_sha256": SHA}),
            ]
            self.assertEqual([r.status_code for r in responses], [403] * 4)
            request.assert_not_called()
        row = self.db.get(assistant_rag.PublicRagSubmission, SUBMISSION_ID)
        self.db.refresh(row)
        self.assertEqual(row.status, "pending")
        self.assertEqual(row.events, [])
        self.assertEqual(self.db.query(assistant_rag.PublicRagSubmission).count(), 1)

    def test_only_checker_can_list_queue(self):
        self.actor = self.maker
        with patch("app.routers.assistant_rag._request") as request:
            response = self.client.get("/api/assistant/v1/rag/public-submissions")
        self.assertEqual(response.status_code, 403)
        request.assert_not_called()

    def test_checker_can_submit_own_document_and_mine_stays_owner_scoped(self):
        self.actor = self.checker
        async def upstream(method, path, *, user_id=None, **kwargs):
            self.assertEqual(user_id,self.checker.id)
            return httpx.Response(200,json={'document':{'id':PERSONAL_ID,'state':'ready','retrievable':True,
                'chunk_count':1,'sha256':SHA,'name':'本人名单.pdf','scope':'law'}})
        with patch('app.routers.assistant_rag._request',upstream):
            response=self.client.post(f'/api/assistant/v1/rag/documents/{PERSONAL_ID}/public-submission')
        self.assertEqual(response.status_code,201,response.text)
        item=response.json()
        self.assertEqual(item['applicant_id'],self.checker.id)
        mine=self.client.get('/api/assistant/v1/rag/public-submissions/mine')
        self.assertEqual(mine.status_code,200,mine.text)
        self.assertEqual([row['submission_id'] for row in mine.json()['submissions']],[item['submission_id']])
        with patch('app.routers.assistant_rag._request') as request:
            self.assertEqual(self.client.post(f"/api/assistant/v1/rag/public-submissions/{item['submission_id']}/approve").status_code,403)
            self.assertEqual(self.client.post(f"/api/assistant/v1/rag/public-submissions/{item['submission_id']}/reject",json={'reason':'本人退回'}).status_code,403)
            request.assert_not_called()
        self.actor=self.maker
        self.assertEqual(self.client.get('/api/assistant/v1/rag/public-submissions/mine').json()['submissions'],[])

    def test_unready_or_nonretrievable_personal_document_cannot_be_submitted(self):
        self.actor = self.maker
        async def upstream(method, path, *, user_id=None, **kwargs):
            return httpx.Response(200, json={"document": {"id": PERSONAL_ID, "state": "ready",
                "retrievable": False, "chunk_count": 0, "sha256": SHA, "name": "名单.pdf", "scope": "law"}})
        with patch("app.routers.assistant_rag._request", upstream):
            response = self.client.post(f"/api/assistant/v1/rag/documents/{PERSONAL_ID}/public-submission")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.db.query(assistant_rag.PublicRagSubmission).count(), 0)

    def test_checker_approval_copies_exact_source_and_publishes_only_when_shared_ready(self):
        self.db.add(assistant_rag.PublicRagSubmission(id=SUBMISSION_ID, owner_id=self.maker.id,
            personal_document_id=PERSONAL_ID, content_sha256=SHA, title="制裁名单.pdf", scope="law",
            status="pending", events=[])); self.db.commit()
        calls = []
        async def upstream(method, path, *, user_id=None, **kwargs):
            calls.append((method, path, user_id, kwargs))
            if path.endswith(PERSONAL_ID) and method == "GET":
                return httpx.Response(200, json={"document": {"id": PERSONAL_ID, "state": "ready",
                    "retrievable": True, "chunk_count": 2, "sha256": SHA, "name": "制裁名单.pdf", "scope": "law"}})
            if path.endswith(PERSONAL_ID + "/source"):
                return httpx.Response(200, content=CONTENT, headers={"content-type": "application/pdf"})
            if path == "/api/v1/documents" and method == "GET":
                return httpx.Response(200, json={"documents": []})
            if path == "/api/v1/ingestions" and method == "POST":
                self.assertEqual(kwargs["files"]["file"][1], CONTENT)
                self.assertEqual(kwargs["data"]["scope"], "law")
                return httpx.Response(202, json={"document": {"id": SHARED_ID, "state": "processing", "sha256": SHA}})
            if path.endswith(SHARED_ID):
                return httpx.Response(200, json={"document": {"id": SHARED_ID, "state": "ready",
                    "retrievable": True, "chunk_count": 2, "sha256": SHA}})
            raise AssertionError((method, path))
        with patch("app.routers.assistant_rag._request", upstream):
            response = self.client.post(f"/api/assistant/v1/rag/public-submissions/{SUBMISSION_ID}/approve")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual((payload["document_id"], payload["shared_document_id"], payload["content_sha256"], payload["status"]),
                         (SHARED_ID, SHARED_ID, SHA, "published"))
        self.assertTrue(any(method == "POST" and path == "/api/v1/ingestions" for method, path, *_ in calls))
        stored = self.db.get(assistant_rag.PublicRagSubmission, SUBMISSION_ID)
        self.assertEqual(stored.status, "published")
        self.assertEqual(stored.personal_document_id, PERSONAL_ID)

    def test_shared_processing_timeout_keeps_submission_unpublished_and_retryable(self):
        self.db.add(assistant_rag.PublicRagSubmission(id=SUBMISSION_ID, owner_id=self.maker.id,
            personal_document_id=PERSONAL_ID, content_sha256=SHA, title="名单.pdf", scope="law",
            status="pending", events=[])); self.db.commit()
        async def upstream(method, path, *, user_id=None, **kwargs):
            if path.endswith(PERSONAL_ID) and method == "GET":
                return httpx.Response(200, json={"document": {"id": PERSONAL_ID, "state": "ready",
                    "retrievable": True, "chunk_count": 1, "sha256": SHA, "scope": "law"}})
            if path.endswith(PERSONAL_ID + "/source"):
                return httpx.Response(200, content=CONTENT)
            if path == "/api/v1/documents" and method == "GET":
                return httpx.Response(200, json={"documents": []})
            if path == "/api/v1/ingestions":
                return httpx.Response(202, json={"document": {"id": SHARED_ID, "state": "processing", "sha256": SHA}})
            if path.endswith(SHARED_ID):
                return httpx.Response(200, json={"document": {"id": SHARED_ID, "state": "processing", "sha256": SHA}})
            raise AssertionError((method, path))
        with patch("app.routers.assistant_rag.PUBLIC_INGEST_POLL_SECONDS", 0), \
             patch("app.routers.assistant_rag._request", upstream):
            response = self.client.post(f"/api/assistant/v1/rag/public-submissions/{SUBMISSION_ID}/approve")
        self.assertEqual(response.status_code, 504)
        stored = self.db.get(assistant_rag.PublicRagSubmission, SUBMISSION_ID)
        self.assertEqual(stored.status, "pending")
        self.assertEqual(stored.shared_document_id, SHARED_ID)

    def test_checker_can_return_with_reason_and_blank_reason_does_not_mutate(self):
        row = assistant_rag.PublicRagSubmission(id=SUBMISSION_ID, owner_id=self.maker.id,
            personal_document_id=PERSONAL_ID, content_sha256=SHA, title="名单.pdf", scope="law",
            status="pending", events=[])
        self.db.add(row); self.db.commit()

        response = self.client.post(
            f"/api/assistant/v1/rag/public-submissions/{SUBMISSION_ID}/reject",
            json={"reason": "  请补充生效日期  "})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "rejected")
        self.assertEqual(response.json()["rejection_reason"], "请补充生效日期")

        row.status = "pending"; row.rejection_reason = ""; self.db.commit()
        response = self.client.post(
            f"/api/assistant/v1/rag/public-submissions/{SUBMISSION_ID}/reject",
            json={"reason": "   "})
        self.assertEqual(response.status_code, 422)
        self.db.expire_all()
        self.assertEqual(self.db.get(assistant_rag.PublicRagSubmission, SUBMISSION_ID).status, "pending")

    def test_shared_sha_mismatch_never_publishes(self):
        self.db.add(assistant_rag.PublicRagSubmission(id=SUBMISSION_ID, owner_id=self.maker.id,
            personal_document_id=PERSONAL_ID, content_sha256=SHA, title="名单.pdf", scope="law",
            status="pending", events=[])); self.db.commit()
        async def upstream(method, path, *, user_id=None, **kwargs):
            if path.endswith(PERSONAL_ID) and method == "GET":
                return httpx.Response(200, json={"document": {"id": PERSONAL_ID, "state": "ready",
                    "retrievable": True, "chunk_count": 1, "sha256": SHA, "scope": "law"}})
            if path.endswith(PERSONAL_ID + "/source"):
                return httpx.Response(200, content=CONTENT)
            if path == "/api/v1/documents" and method == "GET":
                return httpx.Response(200, json={"documents": []})
            if path == "/api/v1/ingestions":
                return httpx.Response(202, json={"document": {"id": SHARED_ID, "state": "ready",
                    "retrievable": True, "chunk_count": 1, "sha256": "0" * 64}})
            raise AssertionError((method, path))
        with patch("app.routers.assistant_rag._request", upstream):
            response = self.client.post(f"/api/assistant/v1/rag/public-submissions/{SUBMISSION_ID}/approve")
        self.assertEqual(response.status_code, 409)
        self.db.expire_all()
        stored = self.db.get(assistant_rag.PublicRagSubmission, SUBMISSION_ID)
        self.assertEqual(stored.status, "pending")
        self.assertEqual(stored.shared_document_id, SHARED_ID)


if __name__ == "__main__":
    unittest.main()
