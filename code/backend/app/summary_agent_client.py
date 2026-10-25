"""审核总结 / 回复邮件生成服务客户端（summary_agent）。

调用约定与 rule_check / review_agent 保持一致：后端只传 task_code，对方需要字段时
自行调用本平台 integration 接口。外部服务未配置或不可用时返回 None，由路由层生成本地 mock
并落库到 t_review_summary。
"""
from __future__ import annotations

import logging
import time

import httpx

from .config import settings

log = logging.getLogger(__name__)

_HEALTH_TTL = 10.0
_health_cache: dict[str, float | bool] = {"ts": 0.0, "ok": False}


def configured() -> bool:
    return bool(settings.SUMMARY_AGENT_BASE_URL.strip())


def health(force: bool = False) -> bool:
    if not configured():
        return False

    now = time.monotonic()
    if not force and (now - float(_health_cache["ts"])) < _HEALTH_TTL:
        return bool(_health_cache["ok"])

    url = settings.SUMMARY_AGENT_BASE_URL.rstrip("/") + settings.SUMMARY_AGENT_HEALTH_PATH
    ok = False
    try:
        resp = httpx.get(url, timeout=settings.SUMMARY_AGENT_HEALTH_TIMEOUT)
        ok = resp.status_code == 200
        if ok:
            try:
                data = resp.json()
                status_value = str(data.get("status", "ok")).lower()
                ok = status_value in {"ok", "ready", "up", "healthy", "1", "true"}
            except Exception:
                ok = True
        log.info("summary_agent health url=%s status=%s ready=%s", url, resp.status_code, ok)
    except Exception as exc:
        log.warning("summary_agent health failed url=%s: %s", url, exc)
        ok = False

    _health_cache["ts"] = now
    _health_cache["ok"] = ok
    return ok


def _coerce_summary(data: object) -> dict[str, str] | None:
    if not isinstance(data, dict):
        return None
    source = data.get("summary") if isinstance(data.get("summary"), dict) else data
    title = source.get("title") or source.get("subject")
    body = source.get("body") or source.get("content") or source.get("mail_body")
    if not body:
        log.warning("summary_agent 响应缺少 body/content: %s", str(data)[:200])
        return None
    return {
        "title": str(title or "境外贷款单据审核结果通知"),
        "body": str(body),
        "remark": str(source.get("remark") or source.get("reason") or "summary_agent"),
    }


def fetch_summary(task_code: str, feedback: str = "") -> dict[str, str] | None:
    if not configured():
        log.info("summary_agent 未配置，使用本地 mock 生成回复邮件草稿。")
        return None
    if not health():
        log.warning("summary_agent 未就绪，使用本地 mock 生成回复邮件草稿。")
        return None

    url = settings.SUMMARY_AGENT_BASE_URL.rstrip("/") + settings.SUMMARY_AGENT_PATH
    try:
        log.info("summary_agent POST %s task_code=%s", url, task_code)
        payload = {"task_code": task_code}
        if feedback.strip():
            payload["feedback"] = feedback.strip()
        resp = httpx.post(url, json=payload, timeout=settings.SUMMARY_AGENT_TIMEOUT)
        if resp.status_code != 200:
            log.warning("summary_agent 非 200: %s %s", resp.status_code, resp.text[:200])
            return None
        return _coerce_summary(resp.json())
    except Exception as exc:
        log.warning("summary_agent 调用失败: %s", exc)
        return None