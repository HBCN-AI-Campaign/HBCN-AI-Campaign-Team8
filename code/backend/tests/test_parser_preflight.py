from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.preflight_parser_config import inspect_process_settings, inspect_ssh_config


TEST_PIN = "SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


class ParserPreflightTests(unittest.TestCase):
    def _config(self, folder, pin=TEST_PIN, host="203.0.113.15", port="22"):
        root = Path(folder)
        resource = root / "ecs.txt"
        resource.write_text(
            f"公网IP: {host}\nSSH端口: {port}\n用户名: tester\nroot初始密码: never-print-this\n",
            encoding="utf-8",
        )
        config = root / "ssh.env"
        config.write_text(
            f"RAG_SSH_RESOURCE_FILE={resource}\nRAG_SSH_HOST_KEY_SHA256={pin}\n",
            encoding="utf-8",
        )
        return config

    def test_ssh_preflight_matches_expected_host_port_and_trusted_pin(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self._config(folder)

            result = inspect_ssh_config(config, "203.0.113.15", 22, TEST_PIN)

            self.assertTrue(all(result.values()))

    def test_ssh_preflight_fails_closed_on_pin_or_host_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self._config(folder)

            result = inspect_ssh_config(config, "203.0.113.16", 22, "SHA256:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB")

            self.assertFalse(result["resource_host_matches_expected"])
            self.assertFalse(result["host_key_pin_matches_trusted_reference"])
            self.assertTrue(result["resource_fields_present"])

    def test_process_environment_only_reports_presence_without_values(self):
        values = {
            "PARSER_VISION_BASE_URL": "https://private.example/v1",
            "PARSER_VISION_API_KEY": "never-print-this",
            "PARSER_VISION_MODEL": "approved-model",
        }
        with patch.dict("os.environ", values, clear=True):
            result = inspect_process_settings()

        self.assertTrue(result["effective_vision_config_complete"])
        self.assertFalse(result["image_input_enabled"])
        self.assertEqual(set(result["process_variables_present"].values()), {True})
        self.assertNotIn("never-print-this", repr(result))

    def test_image_capability_requires_explicit_process_flag(self):
        values = {
            "PARSER_VISION_BASE_URL": "https://private.example/v1",
            "PARSER_VISION_API_KEY": "test-key",
            "PARSER_VISION_MODEL": "approved-model",
            "PARSER_VISION_IMAGE_ENABLED": "true",
        }
        with patch.dict("os.environ", values, clear=True):
            result = inspect_process_settings()

        self.assertTrue(result["effective_vision_config_complete"])
        self.assertTrue(result["image_input_enabled"])


if __name__ == "__main__":
    unittest.main()
