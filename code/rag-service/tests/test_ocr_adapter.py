import io
import unittest
from unittest.mock import Mock, patch

import httpx
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from app.config import settings
from app.ocr import OCRClient
from app.parsing import ParseError, extract_pages


def ocr_response(request_id="doc-123:page:1", filename="page-1.png", text="识别文本"):
    return {
        "error": None,
        "id": request_id,
        "filename": filename,
        "type": "图片",
        "via_ocr": True,
        "text": text,
        "blocks": [{"text": text, "score": 0.99, "box": [1, 2, 3, 4], "page": 1}],
        "chars": len(text),
    }


class OcrAdapterTests(unittest.TestCase):
    def setUp(self):
        self.settings = patch.multiple(
            settings,
            OCR_BASE_URL="https://ocr.example",
            OCR_ENDPOINT_PATH="/analyze",
            OCR_TIMEOUT_SECONDS=2,
            BAILIAN_BASE_URL="",
            BAILIAN_API_KEY="",
        )
        self.settings.start()
        self.addCleanup(self.settings.stop)

    def test_posts_documented_multipart_contract_and_maps_cloud_provenance(self):
        response = Mock(status_code=200)
        response.json.return_value = ocr_response()
        with patch("app.ocr.httpx.post", return_value=response) as request:
            result = OCRClient().extract("page-1.png", b"synthetic-image", request_id="doc-123:page:1")

        self.assertEqual(result["text"], "识别文本")
        self.assertEqual(result["method"], "hsbc_cloud_paddle_ocr")
        self.assertEqual(result["ocr_provider"], "hsbc_cloud_paddle")
        self.assertEqual(result["ocr_request_id"], "doc-123:page:1")
        self.assertEqual(result["ocr_blocks"][0]["box"], [1, 2, 3, 4])
        args, kwargs = request.call_args
        self.assertEqual(args[0], "https://ocr.example/analyze")
        self.assertEqual(kwargs["data"], {"id": "doc-123:page:1"})
        self.assertEqual(kwargs["files"]["file"], ("page-1.png", b"synthetic-image", "image/png"))
        self.assertEqual(kwargs["timeout"], 2)

    def test_rejects_cloud_ocr_http_errors(self):
        response = Mock(status_code=403)
        with patch("app.config.settings.BAILIAN_BASE_URL", "https://vision.example/v1"), \
             patch("app.config.settings.BAILIAN_API_KEY", "synthetic-key"), \
             patch("app.ocr.httpx.post", return_value=response) as request:
            result = OCRClient().extract("evidence.png", b"synthetic", request_id="doc-403")

        self.assertIn("鉴权失败（HTTP 403）", result["error"])
        self.assertEqual(request.call_count, 1)

    def test_no_ocr_url_never_calls_any_model_even_when_bailian_is_configured(self):
        with patch.object(settings, "OCR_BASE_URL", ""), \
             patch.object(settings, "BAILIAN_BASE_URL", "https://vision.example/v1"), \
             patch.object(settings, "BAILIAN_API_KEY", "synthetic-key"), \
             patch("app.ocr.httpx.post") as request:
            result = OCRClient().extract("evidence.png", b"synthetic", request_id="doc-unconfigured")

        self.assertIn("未配置 OCR_BASE_URL", result["error"])
        request.assert_not_called()

    def test_timeout_rate_limit_and_server_error_never_call_a_model_fallback(self):
        failures = [
            (httpx.ReadTimeout("synthetic timeout"), "超时", True),
            (Mock(status_code=429), "HTTP 429", False),
            (Mock(status_code=503), "HTTP 503", False),
        ]
        for failure, expected_message, raises in failures:
            with self.subTest(expected_message=expected_message), \
                 patch.object(settings, "BAILIAN_BASE_URL", "https://vision.example/v1"), \
                 patch.object(settings, "BAILIAN_API_KEY", "synthetic-key"), \
                 patch("app.ocr.httpx.post", **({"side_effect": failure} if raises else {"return_value": failure})) as request:
                result = OCRClient().extract("evidence.png", b"synthetic", request_id="doc-cloud-error")

            self.assertIn(expected_message, result["error"])
            request.assert_called_once()
            self.assertEqual(request.call_args.args[0], "https://ocr.example/analyze")

    def test_gateway_route_can_be_configured_without_changing_payload(self):
        response = Mock(status_code=200)
        response.json.return_value = ocr_response()
        with patch.object(settings, "OCR_ENDPOINT_PATH", "/ocr/analyze"), \
             patch("app.ocr.httpx.post", return_value=response) as request:
            OCRClient().extract("page-1.png", b"synthetic-image", request_id="doc-gateway")

        self.assertEqual(request.call_args.args[0], "https://ocr.example/ocr/analyze")

    def test_malformed_json_and_response_id_mismatch_are_clear_contract_errors(self):
        malformed = Mock(status_code=200)
        malformed.json.side_effect = ValueError("not json")
        with patch("app.ocr.httpx.post", return_value=malformed):
            result = OCRClient().extract("evidence.png", b"synthetic", request_id="doc-json")
        self.assertIn("不是有效 JSON", result["error"])

        mismatch = Mock(status_code=200)
        mismatch.json.return_value = ocr_response(request_id="another-document")
        with patch("app.ocr.httpx.post", return_value=mismatch):
            result = OCRClient().extract("page-1.png", b"synthetic", request_id="doc-expected")
        self.assertIn("ID 与本次请求不匹配", result["error"])

    def test_scanned_pdf_passes_page_request_id_and_keeps_uploaded_image_coordinates(self):
        content = io.BytesIO()
        canvas = Canvas(content)
        canvas.showPage()
        canvas.save()
        with patch("app.parsing.OCRClient") as client:
            client.return_value.extract.return_value = {
                **ocr_response(),
                "method": "hsbc_cloud_paddle_ocr",
                "ocr_provider": "hsbc_cloud_paddle",
                "ocr_request_id": "doc-123:page:1",
                "ocr_type": "图片",
                "ocr_chars": len("识别文本"),
                "ocr_blocks": ocr_response()["blocks"],
            }
            pages = extract_pages("scan.pdf", content.getvalue(), request_id="doc-123")

        self.assertEqual(client.return_value.extract.call_args.kwargs["request_id"], "doc-123:page:1")
        extraction = pages[0]["extraction"]
        self.assertEqual(extraction["method"], "hsbc_cloud_paddle_ocr")
        self.assertEqual(extraction["ocr_coordinate_space"], "submitted_image_pixels")
        self.assertEqual(extraction["ocr_blocks"][0]["box"], [1, 2, 3, 4])
        submitted_image = client.return_value.extract.call_args.args[1]
        with Image.open(io.BytesIO(submitted_image)) as image:
            self.assertEqual(extraction["ocr_image_width_px"], image.width)
            self.assertEqual(extraction["ocr_image_height_px"], image.height)

    def test_image_parse_error_preserves_safe_diagnostic(self):
        with patch("app.parsing.OCRClient") as client:
            client.return_value.extract.return_value = {
                "text": "", "error": "汇丰云 OCR 接口不存在（HTTP 404）", "via_ocr": False,
            }
            with self.assertRaisesRegex(ParseError, "HTTP 404"):
                extract_pages("scan.png", b"synthetic", request_id="doc-404")


if __name__ == "__main__":
    unittest.main()
