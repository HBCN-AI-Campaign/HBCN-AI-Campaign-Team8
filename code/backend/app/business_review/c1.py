"""C1: Jev boundary routing with the shared OpenCode SDK fallback.

No gold labels enter this module. Probabilities are routing scores, not measured
accuracy. A node decision grants no loan approval; original computations stay recorded.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass

import httpx


VERSION = "c1-sdk-v1-20261026"


def answer_json(content):
    """Accept one complete JSON envelope, never extract JSON from prose."""
    text = content.strip()
    fenced = re.fullmatch(r"```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1)
    # Reject duplicate keys rather than let the last yes/no silently win.
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate answer key")
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=unique), bool(fenced)


@dataclass(frozen=True)
class Question:
    id: str
    proposition: str


class C1Client:
    def __init__(self, jev_url, jev_key, llm_url, llm_key, *, timeout=60, glm_timeout=120, transport=None):
        self.jev_url, self.jev_key = jev_url.rstrip("/"), jev_key
        self.llm_url, self.llm_key = llm_url.rstrip("/"), llm_key
        self.http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)
        self.timeout = timeout
        self.glm_timeout = glm_timeout
        self.calls = []

    def close(self):
        self.http.close()

    def _post(self, url, key, body):
        start = time.perf_counter()
        read_timeout = self.glm_timeout if body["model"] == "glm-5.3" else self.timeout
        trace = {"model_requested": body["model"], "seconds": 0, "usage": {}, "error": None,
                 "read_timeout_seconds": read_timeout, "thinking_enabled": body.get("enable_thinking"),
                 "max_output_tokens": body.get("max_tokens"),
                 "reasoning_effort": body.get("reasoning_effort"),
                 "response_format": body.get("response_format"),
                 "request_chars": len(json.dumps(body, ensure_ascii=False, separators=(",", ":")))}
        try:
            if not key or not url.startswith("https://"):
                trace["error"] = "not_configured"
                return None, trace
            response = self.http.post(url, headers={"Authorization": "Bearer " + key}, json=body,
                timeout=httpx.Timeout(read_timeout, connect=min(10, read_timeout)))
            if response.status_code != 200:
                trace["error"] = f"http_{response.status_code}"
                return None, trace
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("invalid body")
            trace["model_returned"] = data.get("model")
            usage = data.get("usage")
            if isinstance(usage, dict):
                trace["usage"] = {k: v for k, v in usage.items() if k.endswith("tokens") and type(v) is int and v >= 0}
                details = usage.get("prompt_tokens_details")
                if isinstance(details, dict) and type(details.get("cached_tokens")) is int:
                    trace["usage"]["cached_input_tokens"] = details["cached_tokens"]
            return data, trace
        except httpx.TimeoutException as exc:
            trace["error"] = "timeout"
            trace["timeout_phase"] = ("read" if isinstance(exc, httpx.ReadTimeout) else
                                      "connect" if isinstance(exc, httpx.ConnectTimeout) else
                                      "write" if isinstance(exc, httpx.WriteTimeout) else "pool")
        except httpx.HTTPError:
            trace["error"] = "transport"
        except (ValueError, TypeError):
            trace["error"] = "invalid_json"
        finally:
            trace["seconds"] = round(time.perf_counter() - start, 6)
            self.calls.append(trace)
        return None, trace

    def jev(self, state, questions):
        data, trace = self._post(self.jev_url + "/systemone", self.jev_key, {
            "model": "jev-latest", "state": state,
            "questions": {q.id: {"type": "noul", "instructions": q.proposition,
                "criteria": {"true": "该陈述成立", "false": "该陈述不成立"}} for q in questions}})
        answers = data.get("answers", {}) if data else {}
        if not isinstance(answers, dict):
            answers = {}
        result = {}
        for q in questions:
            entry = answers.get(q.id)
            p = entry.get("noul") if isinstance(entry, dict) else None
            result[q.id] = p if type(p) in (float, int) and math.isfinite(p) and 0 <= p <= 1 else None
        return result, trace


def run_business_analysis(operation, payload):
    """Late bind the shared SDK adapter; no direct model HTTP fallback."""
    from ..assistant_business import run_business_analysis as execute
    return execute(operation, payload)


def decide(state: str, questions: list[Question], client: C1Client) -> dict:
    if not state.strip() or not questions or len({q.id for q in questions}) != len(questions):
        raise ValueError("C1 requires nonempty state and unique questions")
    digest = hashlib.sha256(json.dumps([state, [(q.id, q.proposition) for q in questions]],
        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    try:
        probabilities, jtrace = client.jev(state, questions)
    except Exception as exc:
        probabilities, jtrace = {}, {"error": type(exc).__name__, "model_requested": "jev-latest"}
    rows, pending = {}, []
    for q in questions:
        p = probabilities.get(q.id)
        valid = type(p) in (int, float) and math.isfinite(p) and 0 <= p <= 1
        row = {"value": None, "status": "needs_review", "stage": "sdk", "p_jev": p if valid else None,
               "confidence": None, "reason": "", "reminder": [], "evidence_refs": [], "trace": [jtrace]}
        rows[q.id] = row
        if valid and (p <= .1 or p >= .9) and not jtrace.get("error"):
            row.update(value=p >= .9, status="pass" if p >= .9 else "fail", stage="jev",
                       route="jev", confidence=p if p >= .9 else 1-p, reason="Jev有效概率达到既有路由边界")
        else:
            row["route"] = "llm_middle" if valid and not jtrace.get("error") else "llm_fallback"
            row["route_reason"] = "middle_probability" if row["route"] == "llm_middle" else jtrace.get("error") or "invalid_or_missing_probability"
            pending.append(q)
    if pending:
        try:
            context = json.loads(state)
            context = context if isinstance(context, dict) else {"context": context}
        except (ValueError, TypeError):
            context = {"context": state}
        definitions = {r.get("rule_id"): r for r in context.get("rules", [])}
        payload = {**context, "items": [{"id": q.id, "definition": q.proposition,
                    "rule_result": definitions.get(q.id), "route": rows[q.id]["route"]} for q in pending]}
        try:
            result = run_business_analysis("rule_review", payload)
        except Exception as exc:
            result = {"items": [], "model_trace": [], "error": "sdk_" + type(exc).__name__}
        if not isinstance(result, dict):
            result = {"items": [], "error": "invalid_sdk_response"}
        if any(name in result and result[name] != payload.get(name) for name in ("task_id", "task_version")):
            result = {"items": [], "error": "sdk_identity_or_version_mismatch"}
        sdk_trace = {"model_requested": "opencode_sdk", "operation": "rule_review",
            "request_chars": len(json.dumps(payload, ensure_ascii=False, default=str)),
            "error": result.get("error"), "model_trace": result.get("model_trace") or []}
        client.calls.append(sdk_trace)
        returned = {}
        duplicates = set()
        for item in result.get("items") or []:
            if not isinstance(item, dict):
                continue
            key = item.get("id")
            if key in returned:
                duplicates.add(key)
            returned[key] = item
        for q in pending:
            row, item = rows[q.id], returned.get(q.id, {})
            status = item.get("status")
            trace = result.get("model_trace") or []
            row["trace"].extend(trace if isinstance(trace, list) else [trace])
            if q.id in duplicates or status not in {"pass", "fail", "needs_review", "not_applicable"}:
                row.update(reason=result.get("error") or "SDK未返回该ID的有效四态初判", service_error="invalid_sdk_item")
                continue
            confidence = item.get("confidence")
            if confidence is not None and (type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1):
                row.update(reason="SDK confidence类型或范围无效", service_error="invalid_sdk_item")
                continue
            if item.get("reason") is not None and not isinstance(item["reason"], str):
                row.update(reason="SDK reason类型无效", service_error="invalid_sdk_item")
                continue
            reminder = item.get("reminder") or []
            if isinstance(reminder, str):
                reminder = [reminder]
            row.update(status=status, value={"pass": True, "fail": False}.get(status),
                confidence=confidence, reason=item.get("reason") or "SDK初判", reminder=reminder,
                evidence_refs=item.get("evidence_refs") or [])
    return {"version": VERSION, "input_sha256": digest, "thresholds": {"low": .1, "high": .9}, "items": rows}
