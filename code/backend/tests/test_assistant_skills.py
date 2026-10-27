"""User journeys S02-S11: persistence, application, privacy and stale edits."""
import unittest
from unittest.mock import patch

import yaml
from app import models
from app.security import create_access_token
from tests import test_assistant_api as fixture


class AssistantSkillsTests(unittest.TestCase):
    setUp = fixture.AssistantApiTests.setUp
    tearDown = fixture.AssistantApiTests.tearDown

    def call(self, method, path, *, headers=None, **kwargs):
        return getattr(self.client, method)("/api/assistant/v1" + path,
                                          headers=headers or self.reviewer_headers, **kwargs)

    def create(self):
        response = self.call("post", "/skills", json={"name": "核对提款", "desc": "检查币种差异",
                                                     "instructions": "逐项核对币种，缺材料时明确告知，不代替审批。"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_create_edit_select_apply_export_delete_journey(self):
        skill = self.create()
        self.assertTrue(skill["can_edit"])
        self.assertEqual(skill["revision"], 1)
        self.assertIn(skill["id"], [item["id"] for item in self.call("get", "/skills").json()])
        saved = self.call("put", f"/skills/{skill['id']}", json={
            "name": "币种核对", "desc": "更新用途", "instructions": "测试专用核对指引，不自动审批", "revision": 1})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 2)
        self.assertEqual(self.call("get", f"/skills/{skill['id']}").json()["name"], "币种核对")
        self.assertEqual(self.call("put", f"/skill-library/{skill['id']}").status_code, 200)
        found = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertTrue(found["installed"])
        exported = self.call("get", f"/skills/{skill['id']}/export").json()
        front, body = exported["content"][4:].split("\n---\n", 1)
        self.assertEqual(yaml.safe_load(front)["name"], skill["id"])
        self.assertIn("测试专用核对指引", body)
        seen = []

        async def fake_agent(message, context, instructions):
            seen.append((message, context, instructions))
            yield {"event": "assistant_result", "answer": "需由有权限审核人员确认。", "citations": []}

        room = self.call("post", "/sessions", json={"task_code": "REVIEWER-ONLY"}).json()
        with patch("app.assistant_service.run_agent_events", fake_agent):
            response = self.call("post", f"/sessions/{room['id']}/messages/stream", json={
                "content": "核对当前材料", "skill_id": skill["id"], "client_message_id": "skill-flow-0001"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(seen), 1)
        self.assertIn("测试专用核对指引", seen[0][2])
        self.assertIn("不得扩大工具权限", seen[0][2])
        self.assertEqual(self.call("delete", f"/skills/{skill['id']}?revision=2").status_code, 200)
        self.assertEqual(self.call("get", f"/skills/{skill['id']}").status_code, 404)
        self.assertFalse(any(row["id"] == skill["id"] for row in self.call("get", "/skill-library").json()))
        self.assertEqual(len(self.call("get", f"/sessions/{room['id']}").json()["messages"]), 2)
        self.assertEqual(self.call("post", f"/sessions/{room['id']}/runs", json={
            "content": "再次核对", "skill_id": skill["id"]}).status_code, 404)

    def test_stale_updates_and_deletes_do_not_overwrite(self):
        skill = self.create()
        body = {"name": "新名称", "desc": "新用途", "instructions": "新指引", "revision": 1}
        self.assertEqual(self.call("put", f"/skills/{skill['id']}", json=body).status_code, 200)
        self.assertEqual(self.call("put", f"/skills/{skill['id']}", json=body).status_code, 409)
        self.assertEqual(self.call("delete", f"/skills/{skill['id']}?revision=1").status_code, 409)
        self.assertEqual(self.call("get", f"/skills/{skill['id']}").json()["revision"], 2)

    def test_private_skills_cannot_be_read_modified_exported_or_applied_by_another_user(self):
        skill = self.create()
        with self.session_factory() as db:
            db.add(models.User(username="other-reviewer", display_name="其他审核人",
                               hashed_password="not-used", role=models.Role.REVIEWER))
            db.commit()
        headers = {"Authorization": f"Bearer {create_access_token('other-reviewer', 'reviewer')}"}
        for method, path, kwargs in [
            ("get", f"/skills/{skill['id']}", {}), ("get", f"/skills/{skill['id']}/export", {}),
            ("put", f"/skills/{skill['id']}", {"json": {"name": "偷改", "desc": "用途", "instructions": "指引", "revision": 1}}),
            ("delete", f"/skills/{skill['id']}?revision=1", {}), ("put", f"/skill-library/{skill['id']}", {}),
        ]:
            self.assertEqual(self.call(method, path, headers=headers, **kwargs).status_code, 404, path)
        self.assertNotIn(skill["id"], [row["id"] for row in self.call("get", "/skills", headers=headers).json()])
        room = self.call("post", "/sessions", headers=headers, json={}).json()
        self.assertEqual(self.call("post", f"/sessions/{room['id']}/runs", headers=headers,
                                  json={"content": "核对", "skill_id": skill["id"]}).status_code, 404)

    def test_builtin_readonly_and_role_and_validation(self):
        builtin = next(row for row in self.call("get", "/skills").json() if not row["can_edit"])
        for method, path, kwargs in [
            ("put", f"/skills/{builtin['id']}", {"json": {"name": "改", "desc": "用途", "instructions": "指引", "revision": 1}}),
            ("delete", f"/skills/{builtin['id']}?revision=1", {}),
        ]:
            self.assertEqual(self.call(method, path, **kwargs).status_code, 403)
        for field, value in [("name", "  "), ("desc", "  "), ("instructions", "  "), ("instructions", "x" * 12001)]:
            body = {"name": "名称", "desc": "用途", "instructions": "指引", field: value}
            self.assertEqual(self.call("post", "/skills", json=body).status_code, 422)
        self.assertEqual(self.call("post", "/skills", headers=self.operator_headers,
                                  json={"name": "名称", "desc": "用途", "instructions": "指引"}).status_code, 403)

    def test_collection_tracks_skill_versions(self):
        skill = self.create()
        self.call("put", f"/skill-library/{skill['id']}")
        self.call("put", f"/skills/{skill['id']}", json={"name": "更新", "desc": "用途", "instructions": "新指引", "revision": 1})
        row = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertTrue(row["update_available"])
        self.call("put", f"/skill-library/{skill['id']}")
        row = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertFalse(row["update_available"])
        self.call("delete", f"/skill-library/{skill['id']}")
        row = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertFalse(row["installed"])
