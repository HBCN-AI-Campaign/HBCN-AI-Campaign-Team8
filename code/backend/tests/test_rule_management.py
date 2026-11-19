"""Offline, file-backed persistence/API tests; never import the running app."""
import copy
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.database import Base, get_db
from app.rule_management.catalog import field_catalog, initial_catalog
from app.rule_management.migrate import migrate
from app.rule_management.models import RuleHead, RuleRevision, TABLES
from app.rule_management.schemas import RuleEdit
from app.rule_management.sdk_adapter import finding_metadata, sdk_binding
from app.rule_management.service import (
    VersionConflict, capture_snapshot, get_revision, history, list_rules, save_revision,
)
from app.routers.rule_management import router
from app.security import create_access_token


class RuleManagementTests(unittest.TestCase):
    rule_id = "R17S01"

    def setUp(self):
        original_connect = socket.socket.connect
        def offline_connect(sock, address):
            caller = sys._getframe(1)
            if (caller.f_code.co_name == "_fallback_socketpair"
                    and caller.f_globals.get("__name__") == "socket"):
                # Windows asyncio needs its private socketpair, not a service.
                return original_connect(sock, address)
            raise AssertionError("offline tests deny service/network connections")
        self.network = patch("socket.socket.connect", new=offline_connect)
        self.network.start()
        self.addCleanup(self.network.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="rule-management-offline-")
        self.addCleanup(self.temp.cleanup)
        self.engine = self.new_engine("rules.db")
        # Only isolated files are created; provision existing business tables first.
        Base.metadata.create_all(self.engine, tables=[table for table in Base.metadata.sorted_tables
                                                     if table not in TABLES])
        migrate(self.engine, isolated_test=True)
        with Session(self.engine) as db:
            self.reviewer = models.User(username="rule-reviewer", display_name="规则复核人",
                hashed_password="unused", role=models.Role.REVIEWER, is_active=True)
            self.operator = models.User(username="rule-operator", display_name="规则经办人",
                hashed_password="unused", role=models.Role.OPERATOR, is_active=True)
            db.add_all([self.reviewer, self.operator])
            db.commit()
            db.refresh(self.reviewer)
            db.refresh(self.operator)
            db.expunge_all()
        self.client = self.api_client(self.engine)
        self.addCleanup(self.client.close)

    def new_engine(self, name):
        engine = create_engine("sqlite:///" + (Path(self.temp.name) / name).as_posix(),
                               connect_args={"check_same_thread": False})
        @event.listens_for(engine, "connect")
        def foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(engine.dispose)
        return engine

    def api_client(self, engine):
        app = FastAPI()
        app.include_router(router)
        def db_override():
            with Session(engine) as db:
                yield db
        app.dependency_overrides[get_db] = db_override
        return TestClient(app)

    def headers(self, actor=None):
        user = actor or self.reviewer
        return {"Authorization": "Bearer " + create_access_token(user.username, user.role.value)}

    def edit(self, current, *, keys=("amount", "currency", "payment_account"), **changes):
        payload = dict(expected_version=current["version"], description="核对材料中声明的提款和支付条件",
            ai_prompt="依据本次授权原文逐项检查；保留计算差异与尚缺证据，不预设答案。",
            dependencies=[dict(document_type="DRAWDOWN_INSTRUCTION", field_key=key) for key in keys],
            importance="high", enabled=True, reason="")
        return RuleEdit(**{**payload, **changes})

    def test_catalog_has_86_definitions_not_material_instances_and_migration_is_idempotent(self):
        actual = initial_catalog()
        self.assertEqual((len(actual), len({row["rule_id"] for row in actual}),
                          len({row["rule_no"] for row in actual})), (86, 86, 33))
        known = {(f["document_type"], f["field_key"]) for f in field_catalog()}
        self.assertTrue(all((d["document_type"], d["field_key"]) in known
                            for r in actual for d in r["dependencies"]))
        self.assertEqual(migrate(self.engine, isolated_test=True), 86)
        # Separate connection/Session reads actual committed records from disk.
        with Session(self.engine) as db:
            self.assertEqual(len(list_rules(db)), 86)
            self.assertEqual(db.scalar(select(func.count()).select_from(RuleRevision)), 86)
            self.assertEqual(db.scalar(select(func.count()).select_from(models.ReviewTask)), 0)
        with self.assertRaises(RuntimeError):
            migrate(self.engine)  # SQLite cannot become a production fallback.

    def test_three_to_two_fields_preserves_old_persisted_run_and_inflight_snapshot(self):
        with Session(self.engine) as db:
            current = get_revision(db, self.rule_id)
            three = save_revision(db, self.rule_id, self.edit(current), self.reviewer)
            db.commit()
            old_snapshot = capture_snapshot(db)
            documents = [{"doc_id": 101, "type_code": "DRAWDOWN_INSTRUCTION",
                          "fields": dict(amount="100", currency="USD", payment_account="123")},
                         {"doc_id": 102, "type_code": "DRAWDOWN_INSTRUCTION",
                          "fields": dict(amount="200", currency="USD", payment_account="456")}]
            old_binding = sdk_binding(old_snapshot, self.rule_id, "MATERIAL-101:R17S01",
                                      documents, document_ids={101})
            old_metadata = finding_metadata(old_binding)
            task = models.ReviewTask(task_code="RULE-OFFLINE", borrower="Synthetic",
                drawdown_currency="USD", drawdown_amount="100", needs_recheck=False)
            db.add(task)
            db.flush()
            run = models.BusinessReviewRun(task_id=task.id, input_hash="a" * 64, status="needs_review",
                findings=[dict(finding_id=old_binding["finding_id"], rule_id=self.rule_id,
                               status="pass", risk_level="low", **old_metadata)], decision_model={})
            db.add(run)
            db.commit()
            run_id, task_id = run.id, task.id
            old_json = json.dumps(run.findings, sort_keys=True)
        # A new request saves two dependencies, opposite importance and disabled.
        with Session(self.engine) as db, patch("app.business_review.c1.run_business_analysis",
                                               side_effect=AssertionError("saving must not call SDK")) as sdk:
            new = save_revision(db, self.rule_id,
                self.edit(three, keys=("amount", "currency"), importance="low", enabled=False,
                          reason="去掉不再适用的字段关联"), self.reviewer)
            db.commit()
            sdk.assert_not_called()
        migrate(self.engine, isolated_test=True)  # Never resets edits to baseline.
        with Session(self.engine) as db:
            new_snapshot = capture_snapshot(db)
            latest = get_revision(db, self.rule_id)
            self.assertEqual((latest["version"], latest["enabled"]), (3, False))
            self.assertEqual(latest["audit"]["actor_id"], self.reviewer.id)
            self.assertEqual(latest["audit"]["previous_version"], 2)
            self.assertEqual(latest["implementation"], current["implementation"])
            self.assertEqual(json.dumps(db.get(models.BusinessReviewRun, run_id).findings, sort_keys=True), old_json)
            self.assertFalse(db.get(models.ReviewTask, task_id).needs_recheck)
            self.assertEqual(db.scalar(select(func.count()).select_from(models.ExecutionRequest)), 0)
            self.assertEqual(len(history(db, self.rule_id)), 3)
        # Resuming the old submitted execution still gets its original three.
        resumed = sdk_binding(old_snapshot, self.rule_id, "MATERIAL-101:R17S01", documents, document_ids={101})
        fresh = sdk_binding(new_snapshot, self.rule_id, "MATERIAL-101:R17S01", documents, document_ids={101})
        second = sdk_binding(new_snapshot, self.rule_id, "MATERIAL-102:R17S01", documents, document_ids={102})
        self.assertEqual((len(resumed["related_fields"]), len(fresh["related_fields"])), (3, 2))
        self.assertNotEqual(old_snapshot["snapshot_hash"], new_snapshot["snapshot_hash"])
        self.assertEqual(fresh["rule_version"], new["version"])
        self.assertTrue(fresh["skip_ai"])
        self.assertEqual(fresh["deterministic_policy"], "skip_entire_check")
        self.assertNotIn("status", fresh)  # Importance/enabled never manufactures a pass/fail.
        self.assertEqual({r["doc_id"] for r in fresh["related_fields"]}, {101})
        self.assertEqual({r["doc_id"] for r in second["related_fields"]}, {102})
        self.assertNotEqual(fresh["finding_id"], second["finding_id"])
        filtered = finding_metadata(fresh, [
            {"doc_id": 101, "field_key": "payment_account"},  # removed from v3
            {"doc_id": 101, "field_key": "amount", "extra": "ignored"},
            {"doc_id": 101, "field_key": "amount"}, {"doc_id": 102, "field_key": "currency"},
            {"doc_id": True, "field_key": "amount"}, {"doc_id": 101, "field_key": []}])
        self.assertEqual(filtered["ai_related_fields"], [{"doc_id": 101, "field_key": "amount"}])
        self.assertEqual(len(filtered["related_fields"]), 2)
        filtered["rule_revision"]["dependencies"].clear()
        self.assertEqual(len(fresh["rule_revision"]["dependencies"]), 2)

    def test_conflict_and_rollback_do_not_advance_head_or_overwrite_revision(self):
        with Session(self.engine) as first, Session(self.engine) as second:
            original = get_revision(first, self.rule_id)
            stale = get_revision(second, self.rule_id)
            second.rollback()
            saved = save_revision(first, self.rule_id, self.edit(original), self.reviewer)
            first.commit()
            with self.assertRaises(VersionConflict):
                save_revision(second, self.rule_id, self.edit(stale), self.reviewer)
            second.rollback()
            # Force the stale-read/CAS branch independently of the initial check.
            with patch("app.rule_management.service.get_revision", return_value=original):
                with self.assertRaises(VersionConflict):
                    save_revision(second, self.rule_id, self.edit(original), self.reviewer)
            second.rollback()
            rolled = save_revision(second, self.rule_id, self.edit(saved, enabled=False), self.reviewer)
            self.assertEqual(rolled["version"], 3)
            second.rollback()
        with Session(self.engine) as db:
            self.assertEqual(get_revision(db, self.rule_id)["version"], 2)
            self.assertEqual(len(history(db, self.rule_id)), 2)

    def test_data_dependency_requires_a_live_exact_version_and_is_frozen(self):
        document_id = "7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc"
        dependency = {"document_id": document_id, "library": "shared", "owner_id": None, "content_sha256": "d" * 64,
            "purpose": "核对交易参与方是否命中名单", "applicability": "按本次审核日期使用"}
        with Session(self.engine) as db:
            current = get_revision(db, self.rule_id)
            with patch("app.assistant_rule_data_sources.trusted_shared_document", return_value=None):
                with self.assertRaisesRegex(ValueError, "尚未发布、已删除或版本已变化"):
                    save_revision(db, self.rule_id, self.edit(current, data_dependencies=[dependency]), self.reviewer)
            self.assertEqual(get_revision(db, self.rule_id)["version"], current["version"])
            with patch("app.assistant_rule_data_sources.trusted_shared_document",
                       return_value=SimpleNamespace(content_sha256="d" * 64, title="名单")) as validate:
                saved = save_revision(db, self.rule_id,
                    self.edit(current, data_dependencies=[dependency]), self.reviewer)
                validate.assert_called_once_with(db, document_id, "d" * 64)
            db.commit()
            snapshot = capture_snapshot(db)
            self.assertEqual(snapshot["rules"][self.rule_id]["data_dependencies"], [dependency])
            bound = sdk_binding(snapshot, self.rule_id, "PAY-01:R17S01", [])
            self.assertEqual(bound["data_dependencies"], [dependency])
            self.assertEqual(saved["data_dependencies"], [dependency])

    def test_document_only_binding_freezes_sha_and_keeps_prior_metadata(self):
        document_id = "7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc"
        with Session(self.engine) as db, patch(
            "app.assistant_rule_data_sources.trusted_shared_document",
            return_value=SimpleNamespace(content_sha256="d" * 64, title="名单"),
        ) as validate:
            current = get_revision(db, self.rule_id)
            saved = save_revision(db, self.rule_id,
                self.edit(current, data_dependencies=[{"document_id": document_id}]), self.reviewer)
            self.assertEqual(saved["data_dependencies"], [{
                "document_id": document_id, "library": "shared", "owner_id": None,
                "content_sha256": "d" * 64, "purpose": "", "applicability": "",
            }])
            validate.assert_called_once_with(db, document_id, None)
            db.commit()
            previous = {**saved["data_dependencies"][0], "purpose": "历史用途", "applicability": "历史范围"}
            edited = save_revision(db, self.rule_id,
                self.edit(saved, data_dependencies=[previous]), self.reviewer)
            db.commit()
            kept = save_revision(db, self.rule_id,
                self.edit(edited, data_dependencies=[{"document_id": document_id}]), self.reviewer)
            self.assertEqual(kept["data_dependencies"], [previous])
            validate.assert_called_with(db, document_id, "d" * 64)

    def test_multiple_library_dependencies_persist_freeze_and_remove_independently(self):
        document_id = "7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc"
        shared = dict(document_id=document_id, library="shared", owner_id=None,
                      content_sha256="d" * 64, purpose="共享依据", applicability="本次规则")
        personal = dict(document_id=document_id, library="personal", owner_id=self.reviewer.id,
                        content_sha256="e" * 64, purpose="本人依据", applicability="本次规则")
        with Session(self.engine) as db, patch(
            "app.assistant_rule_data_sources.resolve_rule_data_dependency",
            side_effect=lambda db, dependency, actor_id: dependency,
        ) as resolve:
            current = get_revision(db, self.rule_id)
            first = save_revision(db, self.rule_id,
                self.edit(current, data_dependencies=[shared]), self.reviewer)
            db.commit()
            both = save_revision(db, self.rule_id,
                self.edit(first, data_dependencies=[shared, personal]), self.reviewer)
            db.commit()
            snapshot = capture_snapshot(db)
            self.assertEqual(get_revision(db, self.rule_id)["data_dependencies"], [shared, personal])
            self.assertEqual(snapshot["rules"][self.rule_id]["data_dependencies"], [shared, personal])
            self.assertEqual(sdk_binding(snapshot, self.rule_id, "R17S01", [])["data_dependencies"], [shared, personal])
            kept = save_revision(db, self.rule_id,
                self.edit(both, data_dependencies=[personal]), self.reviewer)
            db.commit()
            self.assertEqual(kept["data_dependencies"], [personal])
            self.assertEqual(get_revision(db, self.rule_id)["data_dependencies"], [personal])
            self.assertEqual(snapshot["rules"][self.rule_id]["data_dependencies"], [shared, personal])
            self.assertEqual(history(db, self.rule_id)[1]["data_dependencies"], [shared, personal])
            self.assertEqual(resolve.call_count, 4)

    def test_historical_shared_binding_freezes_live_version_without_approval(self):
        document_id = "7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc"
        with Session(self.engine) as db, patch(
            "app.assistant_rule_data_sources.trusted_shared_document",
            return_value=SimpleNamespace(content_sha256="d" * 64, title="历史共享资料"),
        ) as trusted:
            current = get_revision(db, self.rule_id)
            saved = save_revision(db, self.rule_id,
                self.edit(current, data_dependencies=[{"document_id": document_id}]), self.reviewer)
            trusted.assert_called_once_with(db, document_id, None)
            self.assertEqual(saved["data_dependencies"][0]["content_sha256"], "d" * 64)
            db.commit()
            self.assertEqual(capture_snapshot(db)["rules"][self.rule_id]["data_dependencies"],
                             saved["data_dependencies"])

    def test_revisions_reject_orm_and_direct_sql_mutation(self):
        with Session(self.engine) as db:
            row = db.get(RuleRevision, (self.rule_id, 1))
            row.reason = "overwrite"
            with self.assertRaisesRegex(ValueError, "append-only"):
                db.flush()
            db.rollback()
            with self.assertRaises(IntegrityError):
                db.execute(update(RuleRevision).where(RuleRevision.rule_id == self.rule_id)
                           .values(reason="bulk overwrite"))
            db.rollback()
            with self.assertRaises(IntegrityError):
                db.execute(text("DELETE FROM rule_management_revisions WHERE rule_id=:id"),
                           {"id": self.rule_id})
            db.rollback()
            self.assertEqual(get_revision(db, self.rule_id, 1)["audit"]["reason"],
                             "从实际注册规则与原来源导入；非业务演示数据")

    def test_real_auth_dependencies_enforce_roles_and_invalid_accounts(self):
        base = "/api/settings/rules"
        self.assertEqual(self.client.get(base).status_code, 401)
        read = self.client.get(base, headers=self.headers(self.operator))
        self.assertEqual(read.status_code, 200)
        self.assertTrue(read.json()["can_edit"])
        row = self.client.get(base + "/" + self.rule_id, headers=self.headers()).json()
        body = self.edit(row).model_dump()
        saved = self.client.post(base + "/" + self.rule_id + "/versions", json=body, headers=self.headers(self.operator))
        self.assertEqual(saved.status_code, 201)
        self.assertEqual(saved.json()["audit"]["actor_id"], self.operator.id)
        self.assertEqual(self.client.post(base + "/" + self.rule_id + "/versions",
            json=body, headers=self.headers()).status_code, 409)
        self.assertEqual(len(self.client.get(base + "/" + self.rule_id + "/versions",
            headers=self.headers()).json()["items"]), 2)
        prior = self.client.get(base + "/" + self.rule_id + "/versions/1", headers=self.headers()).json()
        self.assertEqual(prior["version"], 1)
        self.assertEqual(self.client.get(base + "/UNKNOWN", headers=self.headers()).status_code, 404)
        with Session(self.engine) as db:
            db.get(models.User, self.reviewer.id).is_active = False
            db.commit()
        self.assertEqual(self.client.get(base, headers=self.headers()).status_code, 401)

    def test_invalid_structure_or_fields_are_rejected_without_new_revision(self):
        base = "/api/settings/rules/" + self.rule_id + "/versions"
        with Session(self.engine) as db:
            row = get_revision(db, self.rule_id)
        body = self.edit(row).model_dump()
        for patch_body in [
            {"importance": "critical"}, {"expected_version": True}, {"enabled": "true"},
            {"description": "  "}, {"status": "pass"}, {"formula": "return True"},
            {"dependencies": [{"document_type": "DRAWDOWN_INSTRUCTION", "field_key": "missing_key"}]},
            {"dependencies": body["dependencies"] + body["dependencies"][:1]},
        ]:
            response = self.client.post(base, json={**body, **patch_body}, headers=self.headers())
            self.assertEqual(response.status_code, 422, response.text)
        with Session(self.engine) as db:
            self.assertEqual(get_revision(db, self.rule_id)["version"], 1)

    def test_unmigrated_api_returns_503_without_implicit_table_creation(self):
        blank = self.new_engine("unprovisioned.db")
        models.User.__table__.create(blank)
        with Session(blank) as db:
            db.add(models.User(username=self.reviewer.username, display_name="Offline",
                hashed_password="unused", role=models.Role.REVIEWER, is_active=True))
            db.commit()
        with self.api_client(blank) as client:
            response = client.get("/api/settings/rules", headers=self.headers())
            self.assertEqual(response.status_code, 503)
            self.assertIn("尚未迁移", response.json()["detail"])
        self.assertFalse(inspect(blank).has_table(RuleHead.__tablename__))

    def test_snapshot_tampering_or_missing_definition_is_not_replaced_with_latest(self):
        with Session(self.engine) as db:
            snapshot = capture_snapshot(db)
        tampered = copy.deepcopy(snapshot)
        tampered["rules"][self.rule_id]["version"] += 1
        with self.assertRaisesRegex(ValueError, "snapshot hash"):
            sdk_binding(tampered, self.rule_id, "ONE", [])
        tampered = copy.deepcopy(snapshot)
        tampered["rules"][self.rule_id]["description"] = "modified"
        with self.assertRaisesRegex(ValueError, "content hash"):
            sdk_binding(tampered, self.rule_id, "ONE", [])
        with self.assertRaises(LookupError):
            sdk_binding(snapshot, "UNMAPPED_SPECIALIST", "ONE", [])


if __name__ == "__main__":
    unittest.main()
