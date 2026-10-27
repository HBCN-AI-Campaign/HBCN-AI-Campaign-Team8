import io
import unittest
from unittest.mock import Mock, patch

import httpx
from PIL import Image

from app.ocr import OCRClient


def png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(output, format="PNG")
    return output.getvalue()


def configured_client():
    client = OCRClient()
    client.base_url = "http://127.0.0.1:7888"
    client.ocr_token = "ocr-test-token"
    client.timeout = 2
    client.vision_base_url = ""
    client.vision_api_key = ""
    return client


class CloudOcrAdapterTests(unittest.TestCase):
    def test_calls_parser_contract_and_keeps_line_and_column_order(self):
        response = Mock(status_code=200)
        response.json.return_value = {"blocks": [
            {"text": "5,000 USD", "box": [105, 10, 190, 22], "score": 0.99},
            {"text": "用途不变", "box": [10, 42, 90, 54], "score": 0.98},
            {"text": "金额", "box": [10, 10, 42, 22], "score": 0.99},
        ]}
        client = configured_client()
        with patch("app.ocr.httpx.post", return_value=response) as post:
            result = client.extract("page-3.png", png_bytes())

        self.assertEqual(result["text"], "金额\t5,000 USD\n用途不变")
        self.assertEqual(result["method"], "hsbc_cloud_paddle_ocr")
        self.assertEqual(result["ocr_provider"], "hsbc_cloud_paddle")
        args, kwargs = post.call_args
        self.assertEqual(args[0], "http://127.0.0.1:7888/analyze")
        self.assertEqual(kwargs["data"], {"id": "page-3"})
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer ocr-test-token"})
        self.assertEqual(kwargs["files"]["file"][2], "image/png")
        self.assertFalse(kwargs["trust_env"])
        self.assertFalse(kwargs["follow_redirects"])

    def test_refuses_cleartext_external_ocr_and_does_not_send_file(self):
        client = configured_client()
        client.base_url = "http://101.201.232.81/ocr"
        with patch("app.ocr.httpx.post") as post:
            result = client.extract("page-1.png", png_bytes())
        self.assertIn("HTTPS 或本机/SSH 隧道", result["error"])
        post.assert_not_called()

    def test_cloud_timeout_is_reported_without_claiming_model_permission(self):
        client = configured_client()
        with patch("app.ocr.httpx.post", side_effect=httpx.ReadTimeout("synthetic timeout")):
            result = client.extract("page-1.png", png_bytes())
        self.assertIn("汇丰云端 OCR 请求超时", result["error"])

    def test_bad_block_coordinates_fail_closed(self):
        response = Mock(status_code=200)
        response.json.return_value = {"blocks": [
            {"text": "USD 5000", "box": [10, 10, 999, 22], "score": 0.99},
        ]}
        client = configured_client()
        with patch("app.ocr.httpx.post", return_value=response):
            result = client.extract("page-1.png", png_bytes())
        self.assertIn("空结果或格式不符合约定", result["error"])
        self.assertEqual(result["text"], "")

    def test_failure_reports_primary_ocr_and_multimodal_fallback_separately(self):
        client = configured_client()
        client.vision_base_url = "https://models.example/v1"
        client.vision_api_key = "test-key"
        with patch.object(client, "_call_ocr_service", return_value={
            "text": "", "via_ocr": True, "error": "汇丰云端 OCR 请求超时"
        }), patch.object(client, "_call_vision", return_value={
            "text": "", "via_ocr": True,
            "error": "百炼多模态视觉模型请求超时；这不能判断模型是否获准或已停用"
        }):
            result = client.extract("page-1.png", png_bytes())
        self.assertEqual(result["primary_ocr_error"], "汇丰云端 OCR 请求超时")
        self.assertIn("云端 OCR：汇丰云端 OCR 请求超时", result["error"])
        self.assertIn("多模态兜底：百炼多模态视觉模型请求超时", result["error"])


if __name__ == "__main__":
    unittest.main()
