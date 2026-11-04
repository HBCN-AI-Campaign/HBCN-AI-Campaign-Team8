"""User journeys S02-S11: persistence, application, privacy and stale edits."""
import unittest
import hashlib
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
        response = self.call("post", "/skill-library/custom", json={"name": "核对提款", "desc": "检查币种差异",
                                                     "instructions": "逐项核对币种，缺材料时明确告知，不代替审批。"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_create_edit_select_apply_export_delete_journey(self):
        skill = self.create()
        self.assertTrue(skill["editable"])
        self.assertEqual(skill["revision"], 1)
        self.assertIn(skill["id"], [item["id"] for item in self.call("get", "/skills").json()])
        saved = self.call("put", f"/skill-library/custom/{skill['id']}", json={
            "name": "币种核对", "desc": "更新用途", "instructions": "测试专用核对指引，不自动审批", "expected_revision": 1})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 2)
        self.assertEqual(self.call("get", f"/skill-library/{skill['id']}").json()["name"], "币种核对")
        found = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertFalse(found["installed"])
        self.assertEqual(self.call("put", f"/skill-library/{skill['id']}").status_code, 200)
        exported = self.call("get", f"/skill-library/{skill['id']}/export").json()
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
        messages = self.call("get", f"/sessions/{room['id']}").json()["messages"]
        step = next(item for item in messages[-1]["steps"] if item["key"] == f"skill:{skill['id']}")
        self.assertEqual(step["version"], "1.0.2")
        self.assertEqual(step["source"], "personal")
        self.assertEqual(step["content_hash"], hashlib.sha256("测试专用核对指引，不自动审批".encode()).hexdigest())
        self.assertEqual(self.call("delete", f"/skill-library/custom/{skill['id']}?expected_revision=2").status_code, 200)
        self.assertEqual(self.call("get", f"/skill-library/{skill['id']}").status_code, 404)
        self.assertFalse(any(row["id"] == skill["id"] for row in self.call("get", "/skill-library").json()))
        self.assertEqual(len(self.call("get", f"/sessions/{room['id']}").json()["messages"]), 2)
        self.assertEqual(self.call("post", f"/sessions/{room['id']}/runs", json={
            "content": "再次核对", "skill_id": skill["id"]}).status_code, 404)

    def test_stale_updates_and_deletes_do_not_overwrite(self):
        skill = self.create()
        body = {"name": "新名称", "desc": "新用途", "instructions": "新指引", "expected_revision": 1}
        endpoint = f"/skill-library/custom/{skill['id']}"
        self.assertEqual(self.call("put", endpoint, json=body).status_code, 200)
        self.assertEqual(self.call("put", endpoint, json=body).status_code, 409)
        self.assertEqual(self.call("delete", endpoint + '?expected_revision=1').status_code, 409)
        self.assertEqual(self.call("delete", endpoint).status_code, 422)
        self.assertEqual(self.call("get", endpoint).json()["revision"], 2)

    def test_private_skills_cannot_be_read_modified_exported_or_applied_by_another_user(self):
        skill = self.create()
        with self.session_factory() as db:
            db.add(models.User(username="other-reviewer", display_name="其他审核人",
                               hashed_password="not-used", role=models.Role.REVIEWER))
            db.commit()
        headers = {"Authorization": f"Bearer {create_access_token('other-reviewer', 'reviewer')}"}
        for method, path, kwargs in [
            ("get", f"/skill-library/{skill['id']}", {}), ("get", f"/skill-library/{skill['id']}/export", {}),
            ("put", f"/skill-library/custom/{skill['id']}", {"json": {"name": "偷改", "desc": "用途", "instructions": "指引", "expected_revision": 1}}),
            ("delete", f"/skill-library/custom/{skill['id']}?expected_revision=1", {}), ("put", f"/skill-library/{skill['id']}", {}),
        ]:
            self.assertEqual(self.call(method, path, headers=headers, **kwargs).status_code, 404, path)
        self.assertNotIn(skill["id"], [row["id"] for row in self.call("get", "/skills", headers=headers).json()])
        room = self.call("post", "/sessions", headers=headers, json={}).json()
        self.assertEqual(self.call("post", f"/sessions/{room['id']}/runs", headers=headers,
                                  json={"content": "核对", "skill_id": skill["id"]}).status_code, 404)

    def test_builtin_readonly_and_role_and_validation(self):
        builtin = next(row for row in self.call("get", "/skills").json() if not row["editable"])
        for method, path, kwargs in [
            ("put", f"/skill-library/custom/{builtin['id']}", {"json": {"name": "改", "desc": "用途", "instructions": "指引", "expected_revision": 1}}),
            ("delete", f"/skill-library/custom/{builtin['id']}?expected_revision=1", {}),
        ]:
            self.assertEqual(self.call(method, path, **kwargs).status_code, 404)
        for field, value in [("name", "  "), ("desc", "  "), ("instructions", "  "), ("instructions", "x" * 12001)]:
            body = {"name": "名称", "desc": "用途", "instructions": "指引", field: value}
            self.assertEqual(self.call("post", "/skill-library/custom", json=body).status_code, 422)
        self.assertEqual(self.call("post", "/skill-library/custom", headers=self.operator_headers,
                                  json={"name": "名称", "desc": "用途", "instructions": "指引"}).status_code, 201)

    def test_uncollected_project_skill_uses_actual_published_instructions_and_trace(self):
        skill_id = 'business-translate'
        library = self.call('get', '/skill-library').json()
        self.assertFalse(next(item for item in library if item['id'] == skill_id)['installed'])
        detail = self.call('get', f'/skill-library/{skill_id}').json()
        exported = self.call('get', f'/skill-library/{skill_id}/export').json()
        self.assertIn(detail['instructions'], exported['content'])
        seen = []
        async def fake_agent(message, context, instructions):
            seen.append(instructions)
            yield {'event': 'assistant_result', 'answer': '已按指引翻译。', 'citations': []}
        room = self.call('post', '/sessions', json={}).json()
        with patch('app.assistant_service.run_agent_events', fake_agent):
            response = self.call('post', f"/sessions/{room['id']}/messages/stream", json={
                'content': '将 invoice 翻译为中文', 'skill_id': skill_id})
        self.assertEqual(response.status_code, 200)
        self.assertIn(detail['instructions'], seen[0])
        message = self.call('get', f"/sessions/{room['id']}").json()['messages'][-1]
        self.assertEqual(message['content'], '已按指引翻译。')
        step = next(item for item in message['steps'] if item['key'] == f'skill:{skill_id}')
        self.assertEqual(step['version'], detail['version'])
        self.assertEqual(step['source'], 'project')
        self.assertEqual(step['content_hash'], hashlib.sha256(detail['instructions'].encode()).hexdigest())

    def test_collection_tracks_skill_versions(self):
        skill = self.create()
        self.call("put", f"/skill-library/{skill['id']}")
        updated = self.call('put', f"/skill-library/custom/{skill['id']}", json={
            'name': '更新', 'desc': '用途', 'instructions': '新版本核对指引', 'expected_revision': 1})
        self.assertEqual(updated.status_code, 200)
        row = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertTrue(row["update_available"])
        self.call("put", f"/skill-library/{skill['id']}")
        row = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertFalse(row["update_available"])
        self.call("delete", f"/skill-library/{skill['id']}")
        row = next(row for row in self.call("get", "/skill-library").json() if row["id"] == skill["id"])
        self.assertFalse(row["installed"])
