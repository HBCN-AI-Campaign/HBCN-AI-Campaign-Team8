"""Shared OpenCode execution adapter. No chat storage or workflow state changes.

Receives an authorized context and a retrieval callback; it cannot authorize tasks.
Transport, bounded evidence and final-answer validation are owned here once.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from .assistant_evidence import cited_sources, prepare_evidence
from .assistant_readiness import ASSISTANT_PROTOCOL, runtime_readiness, runtime_problem
from .config import settings

logger = logging.getLogger(__name__)

# The runtime owns the model budget; the transport waits a little longer than it
# so the runtime's terminal event can still arrive instead of us cutting a run off.
RUN_TRANSPORT_MARGIN_SECONDS = 5.0


def run_transport_timeout(readiness: dict[str, Any], fallback: httpx.Timeout) -> httpx.Timeout:
    """Size the run transport from the budget the runtime reports.

    Keeping one source for the model budget stops the backend threshold from
    drifting away from the runtime's and cutting a healthy run short.
    """
    budget_ms = readiness.get('run_timeout_ms')
    if isinstance(budget_ms, int) and budget_ms > 0:
        return httpx.Timeout(budget_ms / 1000 + RUN_TRANSPORT_MARGIN_SECONDS, connect=5.0)
    return fallback


def _strip_tool_echo(text: str) -> str:
    """去掉模型在真正调用工具前以纯文本形式回显的工具参数 JSON。

    部分 OpenAI-compatible 模型会在调用 function tool
    之前，把工具调用参数当作普通文本 delta 输出，例如
    ``{"query":"..."}``。这些字符不是给用户的答案，若直接拼进正文会在
    回复开头显示一串原始 JSON。
    """
    if not text:
        return text
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        return text
    try:
        value, end = json.JSONDecoder().raw_decode(stripped)
    except json.JSONDecodeError:
        return text
    if not isinstance(value, (dict, list)):
        return text
    remainder = stripped[end:].strip()
    # 只有去除后仍有实质内容才丢弃；避免把整段纯 JSON 回答删掉。
    if not remainder or remainder.startswith(("{", "[")):
        return text
    # 仅当像工具参数回显（含 query / question / input 等键）时剔除，
    # 降低误删以 JSON 开头的正常回答的风险。
    if isinstance(value, dict) and not any(
        key in value for key in ("query", "question", "input", "parameters")
    ):
        return text
    return remainder


def _safe_final_answer(text: str) -> str | None:
    """Reject obvious analysis/tool-planning text before it reaches users or storage."""
    answer = _strip_tool_echo(text).strip()
    if not answer:
        return None
    folded = answer.casefold()
    # Phrases that only ever come from leaked planning text.
    internal_markers = (
        "我们需要回答用户",
        "用户要求两句话",
        "用户只是问",
        "最终只输出",
        "最终应该是",
        "需要用中文",
        "需要引用任务材料或规则结果",
        "先调用 search_knowledge_base",
        "应调用 search_knowledge_base",
        "当前工具可用",
        "我们可以基于知识库",
        "最终只输出两句话",
        "we need to answer the user",
    )
    # Ordinary operation advice and honest evidence-gap explanations must not
    # disappear merely because they share words with an internal plan.
    preamble_markers = ("analysis:", "reasoning:", "let me think", "chain of thought")
    if any(marker in folded for marker in internal_markers):
        return None
    head = folded[:60]
    if any(head.startswith(marker) for marker in preamble_markers):
        return None
    return answer


# The runtime distinguishes a timed-out run from a failed one. Keep that split in
# what the user reads; unmapped upstream text falls back to our own neutral copy.
_RUNTIME_FAILURE_REASONS = {
    "OpenCode agent run timed out": "模型响应超时，本次未生成答复；可直接重试，或缩小问题范围后重试。",
    "OpenCode agent run did not complete": "模型运行未能完成（上游失败或中断），本次未生成答复；请稍后重试。",
    "OpenCode runtime request failed": "助手内部服务请求失败，本次未生成答复；请稍后重试并检查 runtime。",
}
_RUNTIME_FAILURE_FALLBACK = "OpenCode 助手运行未完成，请稍后重试。"


def runtime_failure_message(message: str) -> str:
    """Only known runtime codes may become user-visible failure reasons."""
    return _RUNTIME_FAILURE_REASONS.get(message, _RUNTIME_FAILURE_FALLBACK)


async def execute_events(
    message: str,
    context: dict[str, Any],
    instructions: str,
    *,
    retrieve,
    configured,
    check_readiness=runtime_readiness,
) -> AsyncIterator[dict[str, Any]]:
    """Invoke the internal OpenCode SDK runtime behind the stable SSE contract."""
    if not configured():
        yield {"event": "warning", "message": "OpenCode runtime 或汇丰模型 API 配置未完成"}
        yield {"event": "assistant_result", "answer": None, "citations": []}
        return
    try:
        timeout = httpx.Timeout(settings.AI_REQUEST_TIMEOUT, connect=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            readiness = await check_readiness(client, settings.ASSISTANT_RUNTIME_URL, settings.ASSISTANT_RUNTIME_TOKEN)
            if not readiness['ready']:
                yield {"event": "warning", "message": runtime_problem(readiness['code'])}
                yield {"event": "assistant_result", "answer": None, "citations": []}
                return
            # Size the run transport from the budget the runtime reports, so the
            # two thresholds cannot drift apart; fall back only for older runtimes.
            run_timeout = run_transport_timeout(readiness, timeout)
            # Check the runtime before starting any external retrieval work.
            retrieval_warnings: list[str] = []
            retrieved = await asyncio.to_thread(retrieve, context, message, retrieval_warnings)
            evidence = prepare_evidence(retrieved, context.get("expert_candidates", []))
            if (len(context.get('documents', [])) + len(context.get('results', [])) > 7
                    or len(evidence) < len(retrieved) + len(context.get('expert_candidates', []))
                    or any(len(str(item.get('text') or '')) > 4000 for item in retrieved)):
                retrieval_warnings.append("本轮只提供部分授权材料片段；未覆盖全部单据与规则，请缩小问题范围或人工复核遗漏项。")
            for index, warning in enumerate(retrieval_warnings):
                yield {"event": "step", "step": {"key": f"retrieval-warning-{index}",
                       "label": "知识库检索提示", "detail": warning, "status": "error"}}
            async with client.stream(
                "POST",
                f"{settings.ASSISTANT_RUNTIME_URL.rstrip('/')}/runs",
                headers={"Authorization": f"Bearer {settings.ASSISTANT_RUNTIME_TOKEN}"},
                timeout=run_timeout,
                json={
                    "assistant_protocol": ASSISTANT_PROTOCOL,
                    "message": message,
                    "instructions": instructions,
                    "conversation": [
                        {"role": item["role"], "content": item["content"][:4_000]}
                        for item in context.get("conversation", [])[-12:]
                    ],
                    "evidence": evidence,
                },
            ) as response:
                response.raise_for_status()
                answer: str | None = None
                result_seen = False
                tool_used = False
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    if event.get("event") == "assistant_result":
                        result_seen = True
                        answer = _safe_final_answer(str(event.get("answer") or ""))
                        citations, valid = cited_sources(answer or '', evidence, tool_used=tool_used)
                        if not valid:
                            answer = None
                            yield {"event": "step", "step": {"key": "citation-warning-invalid",
                                   "label": "依据校验未通过", "detail": "答复引用了本轮未读取或不存在的证据，已拦截，请重新提问。", "status": "error"}}
                        elif tool_used and any(item.get('reference_id') for item in evidence) and not citations:
                            yield {"event": "step", "step": {"key": "citation-warning-missing",
                                   "label": "答复依据提示", "detail": "本轮已读取材料，但答复未标明具体引用；请人工核实，不将候选材料视为已核实依据。", "status": "error"}}
                        if answer:
                            for index in range(0, len(answer), 80):
                                yield {"event": "delta", "delta": answer[index:index + 80]}
                        yield {
                            "event": "assistant_result",
                            "answer": answer,
                            "citations": citations,
                        }
                    elif event.get("event") == "tool":
                        status = event.get("tool", {}).get("status")
                        if status == "completed":
                            tool_used = True
                        yield {
                            "event": "tool",
                            "tool": {
                                "name": "read_authorized_evidence",
                                "status": status if status in {"running", "completed", "error"} else "error",
                                "result_count": sum(bool(item.get('reference_id')) for item in evidence),
                            },
                        }
                    elif event.get("event") == "step" and isinstance(event.get("step"), dict):
                        yield {"event": "step", "step": event["step"]}
                    elif event.get("event") == "warning":
                        yield {"event": "warning",
                               "message": runtime_failure_message(str(event.get("message") or ""))}
                if not result_seen:
                    yield {"event": "assistant_result", "answer": None, "citations": []}
    except httpx.TimeoutException:
        logger.exception("OpenCode assistant runtime request timed out")
        yield {"event": "warning", "message": "助手内部服务响应超时，本次未生成答复；请稍后重试。"}
        yield {"event": "assistant_result", "answer": None, "citations": []}
    except Exception:
        logger.exception("OpenCode assistant runtime request failed")
        yield {"event": "warning", "message": _RUNTIME_FAILURE_FALLBACK}
        yield {"event": "assistant_result", "answer": None, "citations": []}


