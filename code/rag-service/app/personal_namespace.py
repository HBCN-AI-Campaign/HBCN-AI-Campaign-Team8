"""Trusted backend namespace binding for a dedicated personal PostgreSQL service.

No user-controlled SQL identifiers or mutable global settings. Existing services
remain unchanged unless this instance explicitly enables personal namespaces.
"""
from contextvars import ContextVar
import hashlib
import re
import secrets

from starlette.responses import JSONResponse

from .config import settings

current_namespace: ContextVar[str | None] = ContextVar("rag_namespace", default=None)
NAMESPACE_CONTRACT = "personal-pg-v1"


def namespace_schema(namespace: str) -> str:
    if not re.fullmatch(r"u_[a-f0-9]{32}", namespace):
        raise ValueError("Invalid personal namespace")
    digest = hashlib.sha256(f"{settings.RAG_DATABASE_SCHEMA}:{namespace}".encode()).hexdigest()[:40]
    return "ragp_" + digest


class PersonalNamespaceBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        raw = headers.get(b"x-rag-namespace")
        if raw is None:
            return await self.app(scope, receive, send)
        error, status = None, 503
        namespace = raw.decode("ascii", errors="replace")
        if not settings.RAG_PERSONAL_NAMESPACES_ENABLED or settings.RAG_ENGINE != "postgres":
            error = "此实例未开启个人知识库隔离"
        elif not settings.SERVICE_TOKEN or not secrets.compare_digest(
            headers.get(b"authorization", b""), ("Bearer " + settings.SERVICE_TOKEN).encode()
        ):
            error, status = "服务凭证无效", 401
        elif not re.fullmatch(r"u_[a-f0-9]{32}", namespace):
            error, status = "个人知识库标识无效", 422
        if error:
            return await JSONResponse({"detail": error}, status_code=status)(scope, receive, send)
        token = current_namespace.set(namespace)
        async def scoped_send(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []),
                    (b"x-rag-namespace", raw), (b"x-rag-namespace-contract", NAMESPACE_CONTRACT.encode())]}
            await send(message)
        try:
            await self.app(scope, receive, scoped_send)
        finally:
            current_namespace.reset(token)
