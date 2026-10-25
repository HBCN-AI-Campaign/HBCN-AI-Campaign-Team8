import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.preflight_parser_config import build_report, inspect_process_settings, inspect_ssh_config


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

    def test_textin_without_declared_authorization_is_blocked(self):
        values = {
            "PARSER_OCR_PROVIDER": "textin",
            "PARSER_TEXTIN_UPLOAD_AUTHORIZED": "false",
            "TEXTIN_APP_ID": "app-id",
            "TEXTIN_SECRET_CODE": "secret",
        }
        with patch.dict("os.environ", values, clear=True):
            result = inspect_process_settings()

        self.assertEqual(result["ocr_provider"], "textin")
        self.assertTrue(result["textin_credentials_present"])
        self.assertFalse(result["ocr_provider_ready"])
        self.assertEqual(result["ocr_provider_blocker"], "TEXTIN_UPLOAD_NOT_AUTHORIZED")

    def test_textin_ready_requires_credentials_and_authorization(self):
        values = {
            "PARSER_OCR_PROVIDER": "textin",
            "PARSER_TEXTIN_UPLOAD_AUTHORIZED": "true",
            "TEXTIN_APP_ID": "app-id",
            "TEXTIN_SECRET_CODE": "secret",
        }
        with patch.dict("os.environ", values, clear=True):
            result = inspect_process_settings()

        self.assertTrue(result["ocr_provider_ready"])
        self.assertIsNone(result["ocr_provider_blocker"])

        without_credentials = {k: v for k, v in values.items() if k != "TEXTIN_SECRET_CODE"}
        with patch.dict("os.environ", without_credentials, clear=True):
            missing = inspect_process_settings()

        self.assertFalse(missing["ocr_provider_ready"])
        self.assertEqual(missing["ocr_provider_blocker"], "TEXTIN_CREDENTIALS_MISSING")

    def test_paddle_provider_needs_a_base_url_not_an_authorization(self):
        with patch.dict("os.environ", {"PARSER_OCR_PROVIDER": "paddle"}, clear=True):
            blocked = inspect_process_settings()
        self.assertFalse(blocked["ocr_provider_ready"])
        self.assertEqual(blocked["ocr_provider_blocker"], "PADDLE_BASE_URL_MISSING")

        with patch.dict("os.environ", {"PARSER_OCR_PROVIDER": "paddle",
                                      "PARSER_OCR_BASE_URL": "http://127.0.0.1:7888"}, clear=True):
            ready = inspect_process_settings()
        self.assertTrue(ready["ocr_provider_ready"])
        self.assertIsNone(ready["ocr_provider_blocker"])

    def test_report_never_prints_a_credential_value(self):
        values = {
            "PARSER_OCR_PROVIDER": "textin",
            "PARSER_TEXTIN_UPLOAD_AUTHORIZED": "true",
            "TEXTIN_APP_ID": "app-id",
            "TEXTIN_SECRET_CODE": "never-print-this-secret",
        }
        with patch.dict("os.environ", values, clear=True), tempfile.TemporaryDirectory() as folder:
            report = build_report(argparse.Namespace(
                ssh_config_env=str(self._config(folder)),
                expected_ssh_host="203.0.113.15",
                expected_ssh_port=22,
                expected_host_key_sha256=TEST_PIN,
            ))

        self.assertEqual(report["static_route"]["selected_provider"], "textin")
        self.assertNotIn("never-print-this-secret", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
