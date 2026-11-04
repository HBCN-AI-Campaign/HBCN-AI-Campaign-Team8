"""Assistant-owned personal RAG configuration and namespace contract.

Separate from RAG_BASE_URL: pointing a shared-library client at a private upload
flow must never silently publish a user's files into the shared library.
"""
import hashlib
import hmac

import httpx
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from .config import settings
from .assistant_readiness import rag_contract_version_status


class PersonalRagSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    ASSISTANT_PERSONAL_RAG_BASE_URL: str = ""
    ASSISTANT_PERSONAL_RAG_TOKEN: SecretStr = SecretStr("")


personal_settings = PersonalRagSettings()
NAMESPACE_CONTRACT = "personal-pg-v1"


def personal_config(user_id: int):
    base = personal_settings.ASSISTANT_PERSONAL_RAG_BASE_URL.rstrip("/")
    token = personal_settings.ASSISTANT_PERSONAL_RAG_TOKEN.get_secret_value()
    if not base or not token:
        raise ValueError("个人知识库服务未配置；不会转入公共知识库")
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("个人知识库需要有效登录身份")
    digest = hmac.new(settings.JWT_SECRET.encode(), f"assistant-personal-rag:{user_id}".encode(),
                      hashlib.sha256).hexdigest()[:32]
    namespace = "u_" + digest
    return base, {"Authorization": f"Bearer {token}", "Accept": "application/json",
                  "X-RAG-Namespace": namespace}


def verify_namespace(response: httpx.Response, headers):
    if (response.headers.get("X-RAG-Namespace") != headers["X-RAG-Namespace"]
        or response.headers.get("X-RAG-Namespace-Contract") != NAMESPACE_CONTRACT):
        raise ValueError("知识库服务未确认个人隔离，已拒绝访问")


def verify_handshake(response, headers):
    response.raise_for_status()
    verify_namespace(response, headers)
    if response.json().get("contract") != NAMESPACE_CONTRACT:
        raise ValueError("知识库个人隔离接口不兼容")


async def personal_connection(client: httpx.AsyncClient, user_id: int) -> bool:
    """Check this user's authenticated namespace without retrieval/providers.

    This is connection availability, never proof that a document is indexed.
    Do not fall back to the shared library when personal isolation fails.
    """
    try:
        base, headers = personal_config(user_id)
        response = await client.get(base + "/api/v1/namespace", headers=headers)
        verify_handshake(response, headers)
        _, problem = rag_contract_version_status(response.headers)
        return problem is None
    except (httpx.HTTPError, ValueError):
        return False


def personal_request(method: str, path: str, *, user_id: int, **kwargs):
    base, headers = personal_config(user_id)
    with httpx.Client(timeout=settings.ASSISTANT_RAG_REQUEST_TIMEOUT) as client:
        # The legacy service may ignore unknown headers. Validate BEFORE any
        # provider call or upload, never infer isolation from a 200 status alone.
        verify_handshake(client.get(base + "/api/v1/namespace", headers=headers), headers)
        response = client.request(method, base + path, headers=headers, **kwargs)
        response.raise_for_status()
        verify_namespace(response, headers)
        return response
