"""应用配置。

数据库：
  - 默认 SQLite（零依赖，开箱即跑）。
  - 生产/比赛环境切 PostgreSQL（阿里云 RDS PG16，需从队内 ECS 内网连接）：
    在 backend/.env 设置（勿把真实密码提交进仓库）：
        DATABASE_URL=postgresql+psycopg2://<user>:<pass>@pgm-xxx.rwlb.rds.aliyuncs.com:5432/<db>
    连接池：账号连接上限 30，应用池建议 5–10（见 DB_POOL_SIZE / DB_MAX_OVERFLOW）。

规则核对服务（对方同事提供）：
  - RULE_CHECK_BASE_URL 指向对方的规则核对 API。
  - 核对前先探 {RULE_CHECK_BASE_URL}{RULE_CHECK_HEALTH_PATH}；ready 才调用，
    否则回退到本地内置 rule_engine。
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path
from pydantic import SecretStr

# backend/ 目录绝对路径，保证 SQLite 文件位置与启动 cwd 无关
_BACKEND_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_SQLITE = f"sqlite:///{_BACKEND_DIR / 'loan_review.db'}"

# 样本 PDF（随仓库分发） / 上传件（运行时落盘）目录
SAMPLE_PDF_DIR = _BACKEND_DIR / "sample_pdfs"
UPLOAD_DIR = _BACKEND_DIR / "uploads"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- 数据库 ---
    # POC 默认 SQLite（放在 backend/ 下）；生产改为 postgresql+psycopg2://...
    DATABASE_URL: str = _DEFAULT_SQLITE
    # 连接池（仅 PostgreSQL 生效；SQLite 自动忽略）。账号上限 30 → 应用池建议 5–10。
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_PRE_PING: bool = True   # 长连接失效（RDS 断线）自动重连，避免偶发 500

    # --- JWT 鉴权（权限雏形）---
    JWT_SECRET: str = "change-me-in-production-please"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480

    # --- 应用 ---
    APP_NAME: str = "境外贷款单据智能审核平台 · API"
    DEBUG: bool = True
    # Machine-local folder holding the real material sets (see business_review/material_sets.py).
    # Empty disables "load by case number" outright; it must never fall back to the
    # repository's synthetic samples. Materials are referenced in place, never copied.
    BUSINESS_MATERIALS_ROOT: str = ""
    # Optional local acceptance bindings (business_review/cases.py): a manifest mapping
    # a task code to the source material SHA-256 list. Empty/missing is not an error —
    # the case note simply degrades to "逐项审核、未核验项保留未决".
    BUSINESS_REVIEW_CASES_FILE: str = ""
    # Machine-local folder holding the real material sets (see business_review/material_sets.py).
    # Empty disables "load by case number" outright; it must never fall back to the
    # repository's synthetic samples. Materials are referenced in place, never copied.
    BUSINESS_MATERIALS_ROOT: str = ""

    # --- AI assistant runtime ---
    # Provider credentials live only in the isolated OpenCode runtime.
    AI_REQUEST_TIMEOUT: float = 45.0
    # Internal Bun service hosting the OpenCode SDK. Keep this on the private network.
    ASSISTANT_RUNTIME_URL: str = ""
    ASSISTANT_RUNTIME_TOKEN: str = ""
    # Assistant-owned transport budget for enhanced knowledge retrieval.
    ASSISTANT_RAG_REQUEST_TIMEOUT: float = 300.0

    # --- RAG 服务（独立 hbcn-rag-service，当前验收端口 8011）---
    # 助手侧实际调用在 app/assistant_knowledge.py（自建 httpx 调 /api/v1/retrievals）；
    # app/rag_service.py 的 RAGClient 当前仅被其单测使用，尚未接成生产适配层。
    # 未配置时助手回退本地证据。
    RAG_BASE_URL: str = ""          # 例如 http://127.0.0.1:8011
    RAG_SERVICE_TOKEN: str = ""     # 与 rag-service/.env 的 SERVICE_TOKEN 保持一致
    RAG_DOCUMENT_REVIEW_KEY: str = ""  # optional server-side key for quality review endpoints
    # Enhanced RAG has a bounded 240s internal budget; allow transport headroom.
    RAG_REQUEST_TIMEOUT: float = 300.0

    # --- OCR 服务 ---
    # 本地开发时在 .env 里设置为服务器地址；部署到同台服务器后默认值直接可用
    OCR_BASE_URL: str = "http://127.0.0.1:7888"
    OCR_REQUEST_TIMEOUT_SECONDS: float = 180.0

    # Approved decision-model release; credentials are never exposed in repr.
    BUSINESS_REVIEW_DECISION_RELEASE: str = ""
    BUSINESS_REVIEW_DECISION_API_KEY: SecretStr = SecretStr("")
    BUSINESS_REVIEW_C1_ENABLED: bool = False
    BUSINESS_REVIEW_AUTO_ADOPT_CONFIDENCE: float = 0.9
    BUSINESS_REVIEW_JEV_BASE_URL: str = "https://ergouzi.life/v1"
    BUSINESS_REVIEW_JEV_API_KEY: SecretStr = SecretStr("")
    BUSINESS_REVIEW_LLM_BASE_URL: str = ""
    BUSINESS_REVIEW_LLM_API_KEY: SecretStr = SecretStr("")
    BUSINESS_REVIEW_C1_TIMEOUT: float = 60.0
    BUSINESS_REVIEW_C1_GLM_TIMEOUT: float = 120.0

    # --- 规则核对服务（对方同事）---
    # 对方 API 根地址；留空表示未配置 → 直接走本地内置 rule_engine。
    RULE_CHECK_BASE_URL: str = ""
    RULE_CHECK_HEALTH_PATH: str = "/health"   # GET，200 且（可选）body.status in {ok,ready,up}
    RULE_CHECK_PATH: str = "/rule_check"      # POST，提交 task 字段，返回核对结果
    RULE_CHECK_TIMEOUT: float = 30.0          # 单次核对超时（秒）
    RULE_CHECK_HEALTH_TIMEOUT: float = 3.0    # health 探测超时（秒），探测要快

    # Approved decision-model release; credentials are never exposed in repr.
    BUSINESS_REVIEW_DECISION_RELEASE: str = ""
    BUSINESS_REVIEW_DECISION_API_KEY: SecretStr = SecretStr("")


settings = Settings()
