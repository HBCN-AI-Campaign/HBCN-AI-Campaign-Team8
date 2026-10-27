"""Cloud-only OCR client following HSBC's documented analysis contract."""
from __future__ import annotations

import mimetypes
import uuid
from typing import Any

import httpx

from .config import settings

TEXT_EXTENSIONS = {".txt", ".md", ".html", ".htm", ".csv", ".json", ".mmd", ".yaml", ".yml"}


def _read_text(content: bytes) -> str:
    for marker, encoding in ((b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
                             (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"), (b"\xef\xbb\xbf", "utf-8-sig")):
        if content.startswith(marker):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                return content.decode(encoding, errors="replace")
    for encoding in ("utf-8", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


class OCRClient:
    """Calls HSBC's cloud OCR contract using the configured route path."""

    def __init__(self) -> None:
        self.base_url = settings.OCR_BASE_URL.rstrip("/")
        self.endpoint_path = settings.OCR_ENDPOINT_PATH
        self.timeout = settings.OCR_TIMEOUT_SECONDS

    def extract(self, filename: str, content: bytes, request_id: str | None = None) -> dict[str, Any]:
        """Return text and safe provenance; provider response bodies are not exposed."""
        extension = filename[filename.rfind("."):].lower() if "." in filename else ""
        if extension in TEXT_EXTENSIONS:
            return {"text": _read_text(content), "via_ocr": False, "error": None}

        if not self.base_url:
            return self._error("未配置 OCR_BASE_URL（汇丰云 OCR 服务地址）")
        request_id = request_id or str(uuid.uuid4())
        return self._call_ocr_service(filename, content, request_id)

    def _call_ocr_service(self, filename: str, content: bytes, request_id: str) -> dict[str, Any]:
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        try:
            response = httpx.post(
                f"{self.base_url}{self.endpoint_path}",
                data={"id": request_id},
                files={"file": (filename, content, content_type)},
                timeout=self.timeout,
            )
        except httpx.TimeoutException:
            return self._error("汇丰云 OCR 请求超时")
        except httpx.TransportError:
            return self._error("无法连接汇丰云 OCR 服务")
        except httpx.HTTPError:
            return self._error("汇丰云 OCR 请求失败")

        if response.status_code >= 400:
            if response.status_code == 400:
                message = "汇丰云 OCR 拒绝了请求（HTTP 400）；请核对文件类型和请求字段"
            elif response.status_code in {401, 403}:
                message = f"汇丰云 OCR 鉴权失败（HTTP {response.status_code}）"
            elif response.status_code == 404:
                message = f"汇丰云 OCR 接口不存在（HTTP 404）；请核对服务地址和配置路径 {self.endpoint_path}"
            elif response.status_code == 429:
                message = "汇丰云 OCR 请求过于频繁（HTTP 429）"
            elif response.status_code >= 500:
                message = f"汇丰云 OCR 服务端解析失败（HTTP {response.status_code}）"
            else:
                message = f"汇丰云 OCR 请求未成功（HTTP {response.status_code}）"
            return self._error(message)

        try:
            data = response.json()
        except ValueError:
            return self._error("汇丰云 OCR 返回的不是有效 JSON")
        if not isinstance(data, dict):
            return self._error("汇丰云 OCR 返回格式错误：响应应为 JSON 对象")
        if data.get("error"):
            return self._error("汇丰云 OCR 报告文件解析失败")

        if data.get("id") != request_id:
            return self._error("汇丰云 OCR 响应 ID 与本次请求不匹配")
        required_types = {
            "filename": str,
            "type": str,
            "via_ocr": bool,
            "text": str,
            "blocks": list,
        }
        if any(not isinstance(data.get(key), expected) for key, expected in required_types.items()):
            return self._error("汇丰云 OCR 响应缺少有效的必需字段")
        if type(data.get("chars")) is not int or data["chars"] < 0 or data["chars"] != len(data["text"]):
            return self._error("汇丰云 OCR 响应字符数与识别文本不一致")
        if any(not isinstance(block, dict) for block in data["blocks"]):
            return self._error("汇丰云 OCR 坐标块格式错误")

        return {
            "text": data["text"],
            "via_ocr": data["via_ocr"],
            "error": None,
            "method": "hsbc_cloud_paddle_ocr",
            "ocr_provider": "hsbc_cloud_paddle",
            "ocr_request_id": request_id,
            "ocr_type": data["type"],
            "ocr_blocks": data["blocks"],
            "ocr_chars": data["chars"],
        }

    @staticmethod
    def _error(message: str) -> dict[str, Any]:
        return {"text": "", "via_ocr": False, "error": message}
