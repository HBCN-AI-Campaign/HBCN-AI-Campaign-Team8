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
import unicodedata
from copy import deepcopy
from dataclasses import dataclass

import httpx


VERSION = "c1-sdk-v1-20261026"


class ReviewInputMismatch(ValueError):
    """A response for different inputs cannot be applied to this review."""

_HTTP_ERROR_TYPES = {
    "invalid_request_error": "invalid_request",
    "authentication_error": "authentication",
    "permission_error": "permission",
    "not_found_error": "not_found",
    "rate_limit_error": "rate_limited",
    "server_error": "upstream_error",
}
_HTTP_ERROR_CODES = {
    "invalid_request": "invalid_request",
    "invalid_parameter": "invalid_request",
    "model_not_found": "not_found",
    "invalid_api_key": "authentication",
    "insufficient_permissions": "permission",
    "insufficient_quota": "quota",
    "rate_limit_exceeded": "rate_limited",
    "context_length_exceeded": "input_too_large",
    "max_tokens_exceeded": "input_too_large",
}


def _safe_http_error_category(response):
    """Extract only allowlisted categories from an upstream error envelope."""
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return "unknown_http_rejection", content_type or "unknown"
    try:
        envelope = response.json()
    except (ValueError, TypeError):
        return "unknown_http_rejection", content_type
    error = envelope.get("error") if isinstance(envelope, dict) else None
    detail = envelope.get("detail") if isinstance(envelope, dict) else None
    if not isinstance(error, dict) and isinstance(detail, dict):
        error = detail
    if not isinstance(error, dict):
        return "unknown_http_rejection", content_type
    error_type = error.get("type") or error.get("error_type")
    error_code = error.get("code")
    category = (_HTTP_ERROR_TYPES.get(error_type) if isinstance(error_type, str) else None)
    category = category or (_HTTP_ERROR_CODES.get(error_type) if isinstance(error_type, str) else None)
    category = category or (_HTTP_ERROR_CODES.get(error_code) if isinstance(error_code, str) else None)
    return category or "unknown_http_rejection", content_type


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
    def __init__(self, jev_url, jev_key, llm_url, llm_key, *, transport=None):
        self.jev_url, self.jev_key = jev_url.rstrip("/"), jev_key
        self.llm_url, self.llm_key = llm_url.rstrip("/"), llm_key
        # Bound connection/request transfer failures; model execution has no read deadline.
        self.http = httpx.Client(timeout=httpx.Timeout(None, connect=10, write=10, pool=10),
                                 transport=transport, follow_redirects=False)
        self.calls = []

    def close(self):
        self.http.close()

    def _post(self, url, key, body):
        start = time.perf_counter()
        trace = {"model_requested": body["model"], "seconds": 0, "usage": {}, "error": None,
                 "read_timeout_seconds": None, "thinking_enabled": body.get("enable_thinking"),
                 "max_output_tokens": body.get("max_tokens"),
                 "reasoning_effort": body.get("reasoning_effort"),
                 "response_format": body.get("response_format"),
                 "request_chars": len(json.dumps(body, ensure_ascii=False, separators=(",", ":")))}
        if isinstance(body.get("questions"), dict):
            trace["question_count"] = len(body["questions"])
        try:
            if not key or not url.startswith("https://"):
                trace["error"] = "not_configured"
                return None, trace
            response = self.http.post(url, headers={"Authorization": "Bearer " + key}, json=body)
            if response.status_code != 200:
                trace["error"] = f"http_{response.status_code}"
                trace["response_status"] = response.status_code
                trace["response_error_category"], trace["response_content_type"] = _safe_http_error_category(response)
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


def _normalise_quote(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _source_spans(document):
    """Collect material-derived excerpts and their real page numbers."""
    spans = []

    def add(value, page):
        if isinstance(value, str) and value.strip():
            spans.append((_normalise_quote(value), page))

    def walk_source(value, inherited_page=None):
        if isinstance(value, dict):
            page = value.get("page", inherited_page)
            for key, item in value.items():
                if key in {"text", "quote", "excerpt", "clause_text"}:
                    add(item, page)
                else:
                    walk_source(item, page)
        elif isinstance(value, list):
            for item in value:
                walk_source(item, inherited_page)

    walk_source({"sources": document.get("sources") or {},
                 "machine_fields": document.get("machine_fields") or {},
                 "source_context": document.get("source_context") or {}})
    return [(text, page) for text, page in spans if text]


def _evidence_refs_supported(refs, documents):
    if not isinstance(refs, list) or not refs:
        return False
    by_code = {doc.get("doc_code"): doc for doc in documents if isinstance(doc, dict)}
    for ref in refs:
        if not isinstance(ref, dict):
            return False
        doc_code = ref.get("doc_code")
        document = by_code.get(doc_code)
        quote = ref.get("text") or ref.get("quote")
        page = ref.get("page")
        if (document is None or not isinstance(quote, str) or not quote.strip() or
                (page is not None and (type(page) is not int or page < 1))):
            return False
        field_key = ref.get("field_key") or ref.get("field")
        if field_key is not None and field_key not in (document.get("fields") or {}):
            return False
        quote = _normalise_quote(quote)
        if not any(quote in source and (page is None or source_page == page)
                   for source, source_page in _source_spans(document)):
            return False
    return True


def _consistent_group_result(item, rule_result, documents):
    definition = rule_result.get("source_definition") if isinstance(rule_result, dict) else None
    subrules = definition.get("sub_rules") if isinstance(definition, dict) else None
    if not isinstance(subrules, list) or not subrules:
        return True
    results = item.get("subrule_results")
    if not isinstance(results, list) or len(results) != len(subrules):
        return False
    expected = {sub.get("seq") for sub in subrules if isinstance(sub, dict)}
    actual = set()
    statuses = []
    for result in results:
        if not isinstance(result, dict) or type(result.get("seq")) is not int or result["seq"] in actual:
            return False
        if result["seq"] not in expected or result.get("status") not in {"pass", "fail", "needs_review", "not_applicable"}:
            return False
        if not isinstance(result.get("reason"), str) or not result["reason"].strip():
            return False
        if result["status"] != "needs_review" and not _evidence_refs_supported(result.get("evidence_refs"), documents):
            return False
        actual.add(result["seq"])
        statuses.append(result["status"])
    if actual != expected:
        return False
    group_status = item.get("status")
    if group_status == "pass" and any(status in {"fail", "needs_review"} for status in statuses):
        return False
    if group_status == "fail" and "fail" not in statuses:
        return False
    if group_status == "not_applicable" and any(status != "not_applicable" for status in statuses):
        return False
    return True


def _jev_input_evidence(documents):
    """Link the actual input sources, not an invented Jev explanation."""
    refs = []
    for document in documents:
        if not isinstance(document, dict):
            continue
        sources = document.get("sources")
        if sources is None:
            sources = {field: item.get("source") for field, item in (document.get("fields") or {}).items()
                       if isinstance(item, dict)}
        source_document = {**document, "sources": sources}
        for field, source in (sources or {}).items():
            if field not in (document.get("fields") or {}) or not isinstance(source, dict):
                continue
            ref = {**source, "doc_code": document.get("doc_code"), "field_key": field}
            if _evidence_refs_supported([ref], [source_document]):
                refs.append(ref)
    return refs


def decide(state: str, questions: list[Question], client: C1Client, *, jev_state: str | None = None,
           sdk_state: str | None = None) -> dict:
    if not state.strip() or not questions or len({q.id for q in questions}) != len(questions):
        raise ValueError("C1 requires nonempty state and unique questions")
    digest = hashlib.sha256(json.dumps([state, [(q.id, q.proposition) for q in questions]],
        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    try:
        context = json.loads(state)
        context = context if isinstance(context, dict) else {"context": context}
    except (ValueError, TypeError):
        context = {"context": state}
    try:
        jev_context = json.loads(jev_state) if jev_state is not None else context
    except (ValueError, TypeError):
        jev_context = {}
    jev_refs = _jev_input_evidence(jev_context.get("documents") or []) if isinstance(jev_context, dict) else []
    try:
        probabilities, jtrace = client.jev(jev_state if jev_state is not None else state, questions)
    except Exception as exc:
        probabilities, jtrace = {}, {"error": type(exc).__name__, "model_requested": "jev-latest"}
    rows, pending = {}, []
    for q in questions:
        p = probabilities.get(q.id)
        valid = type(p) in (int, float) and math.isfinite(p) and 0 <= p <= 1
        row = {"value": None, "status": "needs_review", "stage": "sdk", "p_jev": p if valid else None,
               "confidence": None, "reason": "", "reminder": [], "evidence_refs": [], "trace": [jtrace]}
        rows[q.id] = row
        if valid and (p <= .1 or p >= .9) and not jtrace.get("error") and jev_refs:
            row.update(value=p >= .9, status="pass" if p >= .9 else "fail", stage="jev",
                       route="jev", confidence=p if p >= .9 else 1-p,
                       reason="Jev依据本轮材料输入给出初判，概率达到既有路由边界；非最终审批",
                       evidence_refs=jev_refs,
                       reminder=["引用为本轮输入原文，Jev未返回逐条文字解释；不代表人工已核实"])
        else:
            middle = valid and .1 < p < .9 and not jtrace.get("error")
            row["route"] = "llm_middle" if middle else "llm_fallback"
            row["route_reason"] = ("middle_probability" if middle else jtrace.get("error") or
                                   ("jev_missing_source_evidence" if valid else "invalid_or_missing_probability"))
            pending.append(q)
    if pending:
        sdk_context = context
        if sdk_state is not None:
            try:
                candidate = json.loads(sdk_state)
                if isinstance(candidate, dict):
                    sdk_context = candidate
            except (ValueError, TypeError):
                pass
        definitions = {r.get("rule_id"): r for r in sdk_context.get("rules", [])}
        payload = {**sdk_context, "items": [{"id": q.id, "definition": q.proposition,
                    "rule_result": definitions.get(q.id), "route": rows[q.id]["route"]} for q in pending]}
        try:
            result = run_business_analysis("rule_review", payload)
        except Exception as exc:
            result = {"items": [], "model_trace": [], "error": "sdk_" + type(exc).__name__}
        if not isinstance(result, dict):
            result = {"items": [], "error": "invalid_sdk_response"}
        if any(name in result and result[name] != payload.get(name) for name in ("task_id", "task_version")):
            raise ReviewInputMismatch('SDK_IDENTITY_OR_VERSION_MISMATCH')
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
            reason = item.get("reason")
            refs = item.get("evidence_refs")
            rule_result = definitions.get(q.id)
            if not isinstance(reason, str) or not reason.strip():
                row.update(reason="SDK缺少具体判定依据", service_error="invalid_sdk_item")
                continue
            reminder = item.get("reminder") or []
            if isinstance(reminder, str):
                reminder = [reminder]
            if not isinstance(reminder, list) or any(not isinstance(value, str) for value in reminder):
                row.update(reason="SDK reminder类型无效", service_error="invalid_sdk_item")
                continue
            # Keep the actual per-subrule analysis even when its overall verdict
            # needs review; evidence doubts must not erase the returned detail.
            if isinstance(item.get("subrule_results"), list):
                row["subrule_results"] = item["subrule_results"]
            issue, gap = None, None
            if status in {"pass", "fail", "not_applicable"} and not _evidence_refs_supported(
                    refs, sdk_context.get("documents", [])):
                issue, gap = "unsupported_evidence", "SDK结论未能引用并匹配原件证据"
            elif not _consistent_group_result(item, rule_result, sdk_context.get("documents", [])):
                issue, gap = "inconsistent_group_result", "SDK分组结论与子规则结果不完整或矛盾"
            if issue:
                # A usable analysis with an evidence/consistency doubt is not a
                # failed service call. Keep its original answer for audit, but
                # do not expose unmatched quotations as verified citations.
                row.update(confidence=confidence, reason=reason + "；待核实：" + gap,
                           reminder=[*reminder, gap],
                           evidence_refs=refs if issue == 'inconsistent_group_result' else [])
                row['trace'].append({'operation': 'rule_review', 'analysis_issue': issue,
                                     'original_result': deepcopy(item)})
                continue
            row.update(status=status, value={"pass": True, "fail": False}.get(status),
                confidence=confidence, reason=reason, reminder=reminder,
                evidence_refs=refs or [])
    return {"version": VERSION, "input_sha256": digest, "thresholds": {"low": .1, "high": .9},
            "items": rows, "sdk_request_chars": sdk_trace["request_chars"] if pending else 0}
