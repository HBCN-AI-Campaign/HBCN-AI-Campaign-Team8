from __future__ import annotations

import json
import asyncio

import httpx
from dotenv import dotenv_values
from pydantic import ValidationError

from .config import settings
from .evidence_context import ContextBudgetError, MAX_RUNTIME_BODY_BYTES, RUNTIME_PROTOCOL, payload_bytes, runtime_payload
from .request_control import run_async


FAILURE_MESSAGES = {
    "source_changed": "本轮依据已撤回或发生变化，请重新检索当前有效资料。",
    "runtime_timeout": "模型运行时达到时间上限，本轮未完成；这不表示知识库没有相关资料。",
    "execution_incomplete": "模型执行失败或被中断，本轮未完成；请稍后重试。",
    "runtime_request_failed": "模型运行时请求失败，本轮未完成；请稍后重试。",
    "call_timeout": "模型调用达到本轮时间预算，本轮未完成。",
    "connection_error": "模型服务连接失败或超时，请稍后重试。",
    "empty_answer": "模型服务未返回最终回答，本轮未完成；请稍后重试。",
    "structured_unsupported": "模型运行时与RAG结构化协议或阶段版本不匹配，需要部署方核对配置。",
    "invalid_structured_result": "模型返回的结构化阶段结果未通过校验，本轮未完成。",
}
WARNING_CODES = {
    "OpenCode agent run timed out": "runtime_timeout",
    "OpenCode agent run did not complete": "execution_incomplete",
    "OpenCode runtime request failed": "runtime_request_failed",
}


class RuntimeErrorResponse(RuntimeError):
    def __init__(self, message, *, code=None):
        super().__init__(message)
        self.code = code if code in FAILURE_MESSAGES else None

    @property
    def public_message(self):
        # Never expose arbitrary exception text or an upstream warning body.
        return FAILURE_MESSAGES.get(self.code, "模型服务未完成本轮请求，请稍后重试。")


def runtime_token():
    token = settings.ASSISTANT_RUNTIME_TOKEN.get_secret_value()
    if not token and settings.ASSISTANT_RUNTIME_RESOURCE_FILE:
        try:
            token = dotenv_values(settings.ASSISTANT_RUNTIME_RESOURCE_FILE).get("ASSISTANT_RUNTIME_TOKEN") or ""
        except OSError:
            raise RuntimeErrorResponse("OpenCode SDK 服务凭证文件无法读取") from None
    return token


class SDKRuntime:
    @property
    def configured(self):
        return bool(settings.ASSISTANT_RUNTIME_URL and runtime_token())

    def health(self):
        if not self.configured:
            return False
        try:
            response = httpx.get(
                f"{settings.ASSISTANT_RUNTIME_URL.rstrip('/')}/readyz",
                headers={"Authorization": f"Bearer {runtime_token()}"}, timeout=5,
            )
            if not response.is_success:
                return False
            payload = response.json()
            ready = (isinstance(payload, dict) and payload.get("status") == "ready"
                    and payload.get("configured") is True
                    and type(payload.get("assistant_protocol")) is int
                    and payload["assistant_protocol"] == RUNTIME_PROTOCOL)
            if ready and settings.RAG_RUNTIME_MODE == "structured":
                from .runtime_schemas import MACHINE_PROTOCOL, schema_manifest
                ready = (type(payload.get("machine_protocol")) is int
                         and payload["machine_protocol"] == MACHINE_PROTOCOL
                         and payload.get("stage_schemas") == {
                             stage: item["sha256"] for stage, item in schema_manifest()["stages"].items()})
            elif ready and "machine_protocol" in payload:
                # This dedicated sidecar has no legacy /runs route.
                ready = False
            return ready
        except (httpx.HTTPError, ValueError):
            return False

    def complete(self, *, message, instructions, evidence, conversation=None, timeout_seconds=None, stage=None):
        if not self.configured:
            raise RuntimeErrorResponse("OpenCode SDK 运行时尚未配置")
        try:
            payload = runtime_payload(message=message, instructions=instructions, evidence=evidence, conversation=conversation)
            if settings.RAG_RUNTIME_MODE == "structured":
                from .runtime_schemas import MACHINE_PROTOCOL, STAGES, schema_entry
                if stage not in STAGES:
                    raise RuntimeErrorResponse(FAILURE_MESSAGES["structured_unsupported"], code="structured_unsupported")
                payload.update(machine_protocol=MACHINE_PROTOCOL, stage=stage, schema_sha256=schema_entry(stage)["sha256"])
            if payload_bytes(payload) > MAX_RUNTIME_BODY_BYTES:
                raise ContextBudgetError("SDK 请求体超过字节预算，不能静默截断")
        except ContextBudgetError as exc:
            raise RuntimeErrorResponse(str(exc)) from None
        duration = min(settings.RAG_ANSWER_TIMEOUT_SECONDS, timeout_seconds) if timeout_seconds is not None else settings.RAG_ANSWER_TIMEOUT_SECONDS
        if duration <= 0:
            raise RuntimeErrorResponse("OpenCode SDK 调用预算已耗尽")
        return run_async(lambda: self._complete(payload, duration))

    async def _complete(self, payload, duration):
        failure_code = None
        structured = "machine_protocol" in payload
        try:
            async with asyncio.timeout(duration):
                async with httpx.AsyncClient(timeout=httpx.Timeout(duration, connect=min(10, duration)), follow_redirects=False) as client:
                    async with client.stream(
                        "POST", f"{settings.ASSISTANT_RUNTIME_URL.rstrip('/')}{'/rag/runs' if structured else '/runs'}",
                        headers={"Authorization": f"Bearer {runtime_token()}"}, json=payload,
                    ) as response:
                        if not response.is_success:
                            if structured and response.status_code in (404, 422, 501):
                                raise RuntimeErrorResponse(FAILURE_MESSAGES["structured_unsupported"], code="structured_unsupported")
                            raise RuntimeErrorResponse(f"OpenCode SDK 暂不可用（HTTP {response.status_code}）")
                        async for line in response.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            try:
                                event = json.loads(line[5:])
                            except ValueError:
                                continue
                            if not isinstance(event, dict):
                                continue
                            if structured:
                                if event.get("event") == "rag_error":
                                    code = event.get("code")
                                    code = code if isinstance(code, str) and code in FAILURE_MESSAGES else "invalid_structured_result"
                                    raise RuntimeErrorResponse(FAILURE_MESSAGES[code], code=code)
                                if event.get("event") == "rag_result":
                                    return structured_result(event, payload)
                                # A text-mode terminal cannot satisfy the machine contract.
                                if event.get("event") == "assistant_result":
                                    raise RuntimeErrorResponse(FAILURE_MESSAGES["structured_unsupported"], code="structured_unsupported")
                                continue
                            if event.get("event") == "warning":
                                message = event.get("message")
                                code = WARNING_CODES.get(message) if isinstance(message, str) else None
                                failure_code = failure_code or code
                            if event.get("event") == "assistant_result":
                                if failure_code:
                                    raise RuntimeErrorResponse(FAILURE_MESSAGES[failure_code], code=failure_code)
                                answer = event.get("answer")
                                if isinstance(answer, str) and answer.strip():
                                    return answer.strip()
                                raise RuntimeErrorResponse(FAILURE_MESSAGES["empty_answer"], code="empty_answer")
        except TimeoutError:
            code = failure_code or "call_timeout"
            raise RuntimeErrorResponse(FAILURE_MESSAGES[code], code=code) from None
        except httpx.HTTPError:
            code = failure_code or "connection_error"
            raise RuntimeErrorResponse(FAILURE_MESSAGES[code], code=code) from None
        code = failure_code or "empty_answer"
        raise RuntimeErrorResponse(FAILURE_MESSAGES[code], code=code)


def structured_result(event, payload):
    """Transport/schema checks supplement, never replace, the graph's quote checks."""
    from .runtime_schemas import result_model
    try:
        if (type(event.get("machine_protocol")) is not int
                or event["machine_protocol"] != payload["machine_protocol"]
                or event.get("stage") != payload["stage"]
                or event.get("schema_sha256") != payload["schema_sha256"]
                or type(event.get("model_requests")) is not int or event["model_requests"] != 1
                or not isinstance(event.get("result"), dict)):
            raise ValueError("invalid machine terminal")
        # Do not coerce strings, drop extra fields, repair JSON, or supply model defaults on the wire.
        raw = json.dumps(event["result"], ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(raw) > 24_000:
            raise ValueError("machine result exceeds budget")
        result_model(payload["stage"]).model_validate(event["result"])
        return raw
    except (ValidationError, ValueError, TypeError):
        raise RuntimeErrorResponse(FAILURE_MESSAGES["invalid_structured_result"], code="invalid_structured_result") from None
