"""应用配置。

数据库：
  - 生产/比赛使用 PostgreSQL 持久执行（阿里云 RDS PG16，需从队内 ECS 内网连接）：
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
from pydantic import Field, SecretStr

# backend/ 目录绝对路径
_BACKEND_DIR = Path(__file__).resolve().parent.parent

# 上传原件（运行时落盘）目录；仓库演示样本不作为运行时原件来源。
UPLOAD_DIR = _BACKEND_DIR / "uploads"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- 数据库 ---
    # Persistent execution is PostgreSQL-only. SQLite is an explicit test mode.
    DATABASE_URL: str = ""
    BUSINESS_EXECUTION_MODE: str = "postgres"
    BUSINESS_DATABASE_SCHEMA: str = ""
    BUSINESS_WORKER_CONCURRENCY: int = 2
    # Per-case dispatch only; the shared SDK runtime owns total admission.
    BUSINESS_REVIEW_GROUP_CONCURRENCY: int = Field(default=6, ge=1, le=32)
    BUSINESS_STALLED_HEARTBEAT_SECONDS: int = 60
    BUSINESS_MAX_ATTEMPTS: int = 3
    # 连接池（仅 PostgreSQL 生效；SQLite 自动忽略）。账号上限 30 多人共用 → 本机池要克制。
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_TIMEOUT: float = 300.0  # 慢环境等待已有连接释放，不增加连接数。
    DB_POOL_PRE_PING: bool = True   # 长连接失效（RDS 断线）自动重连，避免偶发 500
    DB_POOL_RECYCLE: int = -1       # >0 时按秒回收空闲连接，避免长期占用共享配额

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
    # Backend callback as seen by the runtime; override for containers/remote hosts.
    ASSISTANT_WORKSPACE_URL: str = "http://127.0.0.1:8001/api/assistant/v1/workspace"
    # Assistant-owned transport budget for enhanced knowledge retrieval.
    ASSISTANT_RAG_REQUEST_TIMEOUT: float = 300.0

    # --- RAG 服务（独立 hbcn-rag-service，当前验收端口 8011）---
    # 助手侧实际调用在 app/assistant_knowledge.py（自建 httpx 调 /api/v1/retrievals）；
    # app/rag_service.py 的 RAGClient 当前仅被其单测使用，尚未接成生产适配层。
    # 未配置时助手回退本地证据。
    RAG_BASE_URL: str = ""          # 例如 http://127.0.0.1:8011
    RAG_SHARED_READ_ONLY: bool = False  # Local comparison can read shared sources without publishing changes.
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
    # User-adopted Demo comparison sources (2026-11-13), not formal bank standards.
    # Enabled in this Demo release; non-Demo deployments can explicitly disable it.
    DEMO_COMMITMENT_BASELINE_ENABLED: bool = True
    # 业务初审模型研判总开关（SharedAIJudgment）。从 .env 读取；
    # 关闭时语义规则不调用模型，保持纯规则结论。
    BUSINESS_REVIEW_LLM_ENABLED: bool = False
    BUSINESS_REVIEW_AUTO_ADOPT_CONFIDENCE: float = 0.9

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
