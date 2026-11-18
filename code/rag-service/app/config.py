from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, SecretStr, field_validator


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    SERVICE_TOKEN: str = ""
    BUSINESS_SOURCE_ROOT: str = ""

    # --- 正式检索底座：RAGFlow ---
    RAG_ENGINE: Literal["ragflow", "local", "postgres", "auto"] = "auto"
    RAGFLOW_BASE_URL: str = ""
    RAGFLOW_API_KEY: str = ""
    RAGFLOW_BUSINESS_RULES_DATASET_ID: str = ""
    RAGFLOW_PROJECT_DESIGN_DATASET_ID: str = ""
    RAGFLOW_BUSINESS_RULES_DATASET_NAME: str = "hbcn-team8-business-rules"
    RAGFLOW_PROJECT_DESIGN_DATASET_NAME: str = "hbcn-team8-project-design"
    RAGFLOW_LANGUAGE: str = "Chinese"
    RAGFLOW_PARSER_ID: str = "general"
    REQUEST_TIMEOUT_SECONDS: float = 60.0
    MAX_UPLOAD_BYTES: int = 50 * 1024 * 1024
    UPLOAD_TIMEOUT_SECONDS: int = 900
    PARSE_POLL_INTERVAL_SECONDS: float = 5.0
    PARSE_POLL_TIMEOUT_SECONDS: float = 900.0

    # --- 本地试运行引擎：百炼 Embedding + SQLite 向量库 + OCR ---
    # 未配置 RAGFLOW 时生效；便于在无 Docker 的机器上先跑通查询/入库/UI。
    BAILIAN_BASE_URL: str = ""          # OpenAI 兼容地址，如 https://llm-xxx.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
    BAILIAN_API_KEY: str = ""
    EMBEDDING_MODEL: str = "qwen3.7-text-embedding-flash"
    # Conservative local budget. Set a shared absolute path for multiple
    # services on one host to coordinate requests using the same provider key.
    EMBEDDING_RATE_LIMIT_TOKENS: int = Field(default=0, ge=0, le=1000000)
    EMBEDDING_RATE_LIMIT_WINDOW_SECONDS: float = Field(default=6.0, gt=0, le=60)
    EMBEDDING_RATE_LIMIT_STATE_FILE: str = ""
    LOCAL_STORE_PATH: str = "rag_store.sqlite3"   # 相对 rag-service 根目录
    OCR_BASE_URL: str = ""   # 汇丰云 OCR 服务 origin
    OCR_ENDPOINT_PATH: str = "/analyze"  # 同机/SSH 隧道默认路由；网关可配置为 /ocr/analyze
    OCR_TIMEOUT_SECONDS: float = 300.0
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 80

    RAG_DATABASE_URL: SecretStr = SecretStr("")
    RAG_DATABASE_RESOURCE_FILE: str = ""
    RAG_SSH_RESOURCE_FILE: str = ""
    RAG_SSH_HOST_KEY_SHA256: str = ""
    RAG_POSTGRES_SSLMODE: Literal["require", "verify-full", "disable"] = "require"
    RAG_DATABASE_SCHEMA: str = "hbcn_rag"
    # Dedicated local/personal instance only; never enable on a shared service.
    RAG_PERSONAL_NAMESPACES_ENABLED: bool = False
    RAG_VECTOR_TABLE: str = "chunks_v1"
    EMBEDDING_DIMENSIONS: int = Field(default=1024, ge=1, le=2000)
    RAG_DATA_DIR: str = "data"
    RAG_MAX_DOCUMENT_PAGES: int = Field(default=500, ge=1, le=2000)
    RAG_MAX_TEXT_CHARS: int = Field(default=2_000_000, ge=1000)
    RAG_RETRIEVAL_MIN_SCORE: float = Field(default=0.35, ge=0, le=1)
    RAG_SEARCH_MODE: Literal["vector", "hybrid"] = "vector"
    RAG_MAX_CONCURRENT_JOBS: int = Field(default=2, ge=1, le=8)
    ASSISTANT_RUNTIME_URL: str = ""
    ASSISTANT_RUNTIME_TOKEN: SecretStr = SecretStr("")
    ASSISTANT_RUNTIME_RESOURCE_FILE: str = ""
    # The runtime sidecar supports the machine-readable RAG protocol when enabled.
    RAG_RUNTIME_MODE: Literal["legacy", "structured"] = "legacy"
    RAG_ANSWER_TIMEOUT_SECONDS: float = Field(default=90, ge=5, le=240)
    RAG_TOTAL_TIMEOUT_SECONDS: float = Field(default=240, ge=10, le=900)
    RAG_MAX_QUERY_VARIANTS: int = Field(default=4, ge=1, le=6)
    RAG_MAX_RETRIEVAL_QUERIES: int = Field(default=6, ge=1, le=12)
    RAG_RETRIEVAL_CONCURRENCY: int = Field(default=3, ge=1, le=6)
    RAG_MAX_RETRIEVAL_ROUNDS: int = Field(default=2, ge=1, le=3)
    RAG_MAX_CONTEXT_WINDOWS: int = Field(default=80, ge=20, le=200)
    RAG_MAX_CONTEXT_BATCHES: int = Field(default=6, ge=1, le=10)
    RAG_LEGAL_REVIEW_FILE: str = ""
    RAG_REFERENCES_ENABLED: bool = False
    RAG_REFERENCE_PRINCIPALS_FILE: str = ""
    RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE: str = ""
    # Opt-in trusted local operator bridge. Never sent to the browser.
    RAG_UI_DOCUMENT_REVIEW_KEY: SecretStr = SecretStr("")
    RAG_WEB_CONTEXT_ENABLED: bool = False
    RAG_WEB_CONTEXT_PRINCIPALS_FILE: str = ""
    RAG_WEB_CONTEXT_ALLOWED_HOSTS: str = ""
    RAG_WEB_CONTEXT_MAX_AGE_SECONDS: int = Field(default=900, ge=60, le=3600)
    PKULAW_MCP_ENABLED: bool = False
    PKULAW_MCP_TOKEN: SecretStr = SecretStr("")
    PKULAW_MCP_LAW_SEARCH_URL: str = "https://apim-gateway.pkulaw.com/mcp-law-search-service"
    PKULAW_MCP_TIMEOUT_SECONDS: float = Field(default=30, ge=2, le=90)
    PKULAW_MCP_MAX_QUERIES: int = Field(default=2, ge=1, le=3)
    RAG_RERANK_PROVIDER: Literal["disabled", "cohere_compatible"] = "disabled"
    RAG_RERANK_URL: str = ""
    RAG_RERANK_TOKEN: SecretStr = SecretStr("")
    RAG_RERANK_MODEL: str = ""
    RAG_RERANK_REVISION: str = ""
    RAG_RERANK_ALLOW_EXTERNAL: bool = False
    RAG_RERANK_TIMEOUT_SECONDS: float = Field(default=20, ge=1, le=90)

    @field_validator("OCR_ENDPOINT_PATH")
    @classmethod
    def validate_ocr_endpoint_path(cls, value: str) -> str:
        path = value.strip()
        if not path.startswith("/") or path.startswith("//") or "://" in path:
            raise ValueError("OCR_ENDPOINT_PATH 必须是以单个 / 开头的站内路径")
        return path


settings = Settings()
