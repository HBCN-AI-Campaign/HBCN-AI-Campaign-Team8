"""智能审核服务客户端（对接对方同事的 review_agent API）。

职责：点「开始智能处理」时，把一个任务**只传 task_code** 提交给对方智能审核服务，
由对方产出一系列「需处理项」（风险事件 / 人工处理事件 / 执行失败事件）。

与 rule_check_client 一样：对方不可用（未配置 / health 不通 / 调用异常）时不阻断流程，
返回空列表，由上层据实处理（任务仍可进入「待复核」）。

rule_check 与 review_agent 为**同部门、同服务器、同端口、共用 /health**（合并接口文档见
docs/EXTERNAL_SERVICES_API.md）。对方可通过本服务暴露的只读接口按 task 查询全部 t_doc_field
（见 routers/integration.py），因此本平台调用对方时**只需传 task_code**。

约定的接口契约（对方 API 未最终确定前，先按合理约定实现；地址见 config）：

  GET  {REVIEW_AGENT_BASE_URL}{REVIEW_AGENT_HEALTH_PATH}
       → 200 视为就绪。

  POST {REVIEW_AGENT_BASE_URL}{REVIEW_AGENT_PATH}
       请求 JSON: { "task_code": "2026-0001" }
       响应 JSON（任一形状都兼容）:
         { "events": [ ReviewEvent, ... ] }   或直接是 [ ReviewEvent, ... ]
       ReviewEvent:
         {
           "id": "EVT-001",                 # 事件唯一 ID（可空，缺省自动编号）
           "event_type": "risk|manual|failure",  # 风险 / 人工处理 / 执行失败
           "title": "提单真伪存疑",
           "description": "…",              # 详情（可空）
           "suggestion": "…",              # 处置建议（可空）
           "dimension": "C",               # 维度 A~F（可空）
           "severity": "high|medium|low"    # 严重度（可空）
         }
"""
from __future__ import annotations

import logging
import time

import httpx

from .config import settings

log = logging.getLogger(__name__)

# 事件类型枚举（与前端 EVENT_TYPE_NAME 对应）
EVENT_TYPES = {"risk", "manual", "failure"}

_HEALTH_TTL = 10.0
_health_cache: dict[str, float | bool] = {"ts": 0.0, "ok": False}


def configured() -> bool:
    """是否配置了对方智能审核服务地址。未配置 → 不调用（返回空需处理项）。"""
    return bool(settings.REVIEW_AGENT_BASE_URL.strip())


def health(force: bool = False) -> bool:
    """探测对方智能审核服务是否就绪（200 即视为 ready；带 10s 缓存）。"""
    if not configured():
        return False

    now = time.monotonic()
    if not force and (now - float(_health_cache["ts"])) < _HEALTH_TTL:
        return bool(_health_cache["ok"])

    url = settings.REVIEW_AGENT_BASE_URL.rstrip("/") + settings.REVIEW_AGENT_HEALTH_PATH
    ok = False
    try:
        resp = httpx.get(url, timeout=settings.REVIEW_AGENT_HEALTH_TIMEOUT)
        ok = resp.status_code == 200
        log.info("review_agent health url=%s status=%s → ready=%s", url, resp.status_code, ok)
    except Exception as exc:
        log.warning("review_agent health failed url=%s: %s", url, exc)
        ok = False

    _health_cache["ts"] = now
    _health_cache["ok"] = ok
    return ok


def _coerce_event(item: dict, idx: int) -> dict | None:
    """把对方返回的单条事件 dict 规整为内部结构。缺失字段给默认值。"""
    if not isinstance(item, dict):
        return None
    etype = str(item.get("event_type", "")).lower().strip()
    if etype not in EVENT_TYPES:
        log.warning("review_agent 返回未知 event_type=%r，按 manual 处理", item.get("event_type"))
        etype = "manual"
    return {
        "id": str(item.get("id") or f"EVT-{idx + 1:03d}"),
        "event_type": etype,
        "title": str(item.get("title", "") or "（未命名事件）"),
        "description": str(item.get("description", "") or ""),
        "suggestion": str(item.get("suggestion", "") or ""),
        "dimension": str(item.get("dimension", "") or ""),
        "severity": str(item.get("severity", "") or "").lower(),
    }


def fetch_events(task_code: str) -> list[dict]:
    """调用对方智能审核服务，返回需处理项（规整后的 dict 列表）。

    对方未配置 / health 不通 / 调用异常 → 返回空列表（不抛异常，不阻断流程）。
    """
    if not configured():
        log.info("review_agent 未配置，跳过外部智能审核，返回空需处理项。")
        return []
    if not health():
        log.warning("review_agent 未就绪，跳过外部智能审核，返回空需处理项。")
        return []

    url = settings.REVIEW_AGENT_BASE_URL.rstrip("/") + settings.REVIEW_AGENT_PATH
    payload = {"task_code": task_code}
    try:
        log.info("review_agent POST %s  task_code=%s", url, task_code)
        resp = httpx.post(url, json=payload, timeout=settings.REVIEW_AGENT_TIMEOUT)
        if resp.status_code != 200:
            log.warning("review_agent 非 200: %s %s", resp.status_code, resp.text[:200])
            return []
        data = resp.json()
    except Exception as exc:
        log.warning("review_agent 调用失败: %s", exc)
        return []

    raw = data.get("events") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        log.warning("review_agent 响应缺少 events 列表: %s", str(data)[:200])
        return []

    events = [e for e in (_coerce_event(x, i) for i, x in enumerate(raw)) if e is not None]
    log.info("review_agent 返回 %d 个需处理项", len(events))
    return events
