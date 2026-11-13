from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Two approved models with two different jobs (user ruling 2026-10-25; AGENTS.md):
#   text generation + field semantic normalisation -> APPROVED_SEMANTIC_MODEL
#   image / multimodal verification                -> APPROVED_VISION_MODEL
# deepseek-v4.1-flash is NOT multimodal and must never be used for image review.
# Every entry point (service, smoke and evaluation scripts, docs) must name these
# constants, so a check can never validate a model other than the one that runs.
APPROVED_SEMANTIC_MODEL = "deepseek-v4.1-flash"
APPROVED_VISION_MODEL = "qwen3.8-flash"


class ParserSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PARSER_", extra="ignore")

    ocr_base_url: str = ""  # e.g. http://127.0.0.1:7888 or an SSH tunnel
    ocr_token: SecretStr = SecretStr("")
    # User-authorized 2026-10-24 rollout: xParse first, HSBC Paddle as fallback.
    # Credential presence alone still does not authorize uploading documents.
    ocr_provider: Literal["textin", "paddle"] = "textin"
    # Uploading a document to TextIn is a separate data-processing decision.
    # Keep it fail-closed even when TextIn credentials are present.
    textin_upload_authorized: bool = False
    vision_base_url: str = ""
    vision_api_key: SecretStr = SecretStr("")
    # Text semantic extraction and image verification use separate approved models.
    semantic_model: str = APPROVED_SEMANTIC_MODEL
    vision_model: str = ""
    # 图像输入是单独授权的能力，默认关闭。2026-10-28 业务负责人（肖瑶）批准开启，
    # 用途限于"读原件像素判断勾选/删除/划线"；开启前已用合成勾选框截图做过可用性验证
    # （qwen3.8-flash 正确认出方框内的叉，HTTP 200）。要整体回退改回 False 即可，
    # 关闭时视觉字段会自动落回 VISUAL_REVIEW_REQUIRED 交人工。
    vision_image_enabled: bool = False
    request_timeout: float = Field(default=120, gt=0, le=600)
    auto_adopt_threshold: float = Field(default=.9, ge=.9, le=1)
    max_file_bytes: int = Field(default=30 * 1024 * 1024, gt=0)
    max_batch_bytes: int = Field(default=100 * 1024 * 1024, gt=0)
    max_pages: int = Field(default=80, ge=1, le=500)
    # Reuse a parsed document when the same file meets the same OCR provider and vision model;
    # a different file, provider or model is parsed again. Empty dir means parser_data/cache.
    result_cache_enabled: bool = True
    result_cache_dir: str = ""
    # Where run receipts are written. Empty means parser_data/runs inside the worktree; a real
    # deployment points this at a non-public directory, and tests point it at a temp directory so
    # receipt evidence never mixes with test artifacts.
    runs_dir: str = ""
    max_files: int = Field(default=12, ge=1, le=50)
    max_pixels: int = Field(default=16_000_000, gt=0)
    render_scale: float = Field(default=2.0, ge=1, le=4)
    # One AI HTTP limit shared across all files in an execution process.
    ai_request_concurrency: int = Field(default=12, ge=1, le=32)
    mapping_concurrency: int = Field(default=8, ge=1, le=32)
    semantic_context_pages: int = Field(default=6, ge=1, le=6)
    # Ordinary image extraction keeps its smaller default page context.
    max_vision_pages_per_call: int = Field(default=3, ge=1, le=6)
    regional_retry_pages: int = Field(default=2, ge=0, le=4)
    # Reading existing source images performs no OCR. Keep its call budget
    # independent so an OCR-cache replay can still resolve visual selections.
    selective_visual_call_budget: int = Field(default=2, ge=0, le=4)
    visual_correction_fields: int = Field(default=6, ge=0, le=8)
    max_structure_calls: int = Field(default=10, ge=0, le=24)
    max_terms_calls: int = Field(default=8, ge=0, le=24)


def get_settings() -> ParserSettings:
    cfg = ParserSettings()
    if not cfg.ocr_base_url:
        from ..config import settings

        cfg.ocr_base_url = settings.OCR_BASE_URL
    return cfg
