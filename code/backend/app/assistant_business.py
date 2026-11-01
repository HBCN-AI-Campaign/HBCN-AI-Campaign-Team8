"""Structured AI business execution adapter.

This module is deliberately separate from the chat assistant.  It sends an
authorized, versioned business payload to the existing OpenCode runtime and
returns a DTO for the owning workflow to persist in its transaction.  It never
writes task or review tables and it never applies an acceptance threshold.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any, Literal
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import httpx

from .assistant_readiness import ASSISTANT_PROTOCOL, runtime_readiness
from .config import settings

class _ResultItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    confidence: float | None = Field(default=None, ge=0, le=1)
    reason: str
    reminder: str | list[str] = ""
    evidence_refs: list[dict[str, Any] | str] = Field(default_factory=list)


class _FieldItem(_ResultItem):
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    value: Any = None
    verification_status: Literal["verified", "needs_review", "missing", "conflict", "unreadable"]


class _RuleItem(_ResultItem):
    status: Literal["pass", "fail", "needs_review", "not_applicable"]
    subrule_results: list[dict[str, Any]] = Field(default_factory=list)


class _SemanticItem(_ResultItem):
    equal: bool
    reason: str = ""


OPERATIONS = {"field_resolution", "rule_review", "semantic_match"}
_DEFAULT_TIMEOUT = httpx.Timeout(settings.AI_REQUEST_TIMEOUT, connect=5.0)
_RUNTIME_EVENTS = {"session.execution.failed", "session.execution.interrupted"}
_RUNTIME_TYPES = {
    "provider.rate-limit", "provider.auth", "provider.quota", "provider.content-filter",
    "provider.transport", "provider.internal", "provider.invalid-output", "provider.invalid-request",
    "provider.unsupported-operation", "provider.no-route", "provider.unknown", "provider.timeout",
    "provider.error", "permission.rejected", "tool.execution", "interrupted", "unknown",
    "compaction.failed", "compaction.unavailable", "compaction.interrupted",
}
_RUNTIME_REASONS = {"context_limit", "output_token_limit", "details_withheld", "unknown", "user", "shutdown", "superseded", "inactivity"}


def _error_result(message: str) -> dict[str, Any]:
    return {"items": [], "model_trace": [], "error": message}


def _item_ids(payload: dict[str, Any]) -> list[str]:
    return [str(item.get("id")) for item in payload.get("items", [])
            if isinstance(item, dict) and item.get("id") is not None]


def _safe_runtime_warning(event: dict[str, Any]) -> dict[str, Any] | None:
    """Keep only the runtime's already-safe execution diagnosis in model_trace."""
    if event.get("event") != "warning" or not isinstance(event.get("error"), dict):
        return None
    error = event["error"]
    event_type = error.get("event")
    error_type = error.get("type")
    reason = error.get("reason")
    if not isinstance(event_type, str) or not isinstance(error_type, str):
        return None
    if event_type not in _RUNTIME_EVENTS or error_type not in _RUNTIME_TYPES:
        return None
    trace: dict[str, Any] = {
        "runtime_event": "execution_warning",
        "event": event_type,
        "type": error_type,
        "reason": reason if isinstance(reason, str) and reason in _RUNTIME_REASONS else "unknown",
    }
    status = error.get("status")
    if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
        trace["status"] = status
    return trace


def _business_instructions(operation: str) -> str:
    if operation == "semantic_match":
        return (
            "Return JSON only, with object {items:[...]}. "
            "For every input item preserve id exactly and return equal (boolean), "
            "confidence (number or null), reason (string), reminder (string or array), evidence_refs (array). "
            "Judge whether the two values a and b are SEMANTICALLY EQUIVALENT, not just equal strings. "
            "They may be in Chinese or English and may be paraphrases, synonyms, abbreviations vs full names, "
            "or the same entity written differently. "
            "kind hints the comparison domain: name=company/entity names, purpose=loan purpose category, "
            "goods=trade goods/service description, country=country/region, currency=currency, "
            "forbidden_purpose=whether value 'a' expresses a forbidden loan purpose, account=account numbers, "
            "text=general text. "
            "For kind=goods, trade documents describe the SAME cargo at different granularity: "
            "a customs declaration uses the broad HS tariff description (e.g. 非合金钢镀锌卷板, "
            "'non-alloy steel, galvanized, in coils'), while the commercial contract / invoice / waybill "
            "uses a specific brand, grade and dimension (e.g. 'CR POSMAC 1.5 COIL'). "
            "Treat a broad tariff description and a specific grade as SEMANTICALLY EQUIVALENT when they are "
            "compatible on goods category, base material, coating/grade family and product form "
            "(coil/sheet/plate/bar); a specific grade is a subset of the broad tariff description. "
            "Brand or trademark names imply their product family (e.g. POSMAC denotes a Zn-Al-Mg coated "
            "steel coil). Numeric dimensions such as thickness or width do not change the goods identity. "
            "Still return equal=false when the goods category or product form genuinely differs "
            "(e.g. steel coil vs aluminium sheet, hot-rolled vs cold-rolled where the distinction is stated). "
            "For kind=forbidden_purpose, b is empty; return equal=true when value a expresses a forbidden "
            "loan purpose (e.g. shareholder dividend, equity/securities/futures/real-estate investment, "
            "re-lending, bill settlement, bonus payment, penalty payment, inflating fiscal revenue, "
            "new local government hidden debt, or state-prohibited production/trading), else equal=false. "
            "Do not treat mere spelling/case/whitespace/format differences as different meaning. "
            "Do not invent facts; when genuinely unable to determine, set equal=false and confidence=null "
            "with a reason explaining the uncertainty. "
            "Set confidence as a number 0..1 or null. Keep reason concise and in Chinese."
        )
    if operation == "field_resolution":
        return (
            "Return JSON only, with object {items:[...]}. "
            "For every input item preserve id exactly and return value (null when not found), "
            "value_origin='ai', verification_status in verified/needs_review/missing/conflict/unreadable, "
            "confidence as a number or null, reason, reminder, evidence_refs. "
            "evidence_refs must be an array of objects, never string citation ids: "
            "[{doc_code: the input item's document code, page: real page number or null, "
            "text: actual source excerpt, bbox: actual coordinates or null}]. "
            "Keep real page/text/BBox without inventing them; missing BBox does not prevent a value. "
            "Use only references belonging to this item's doc_code. Empty references are allowed when unavailable; "
            "explain the gap separately, without withholding an otherwise supported working value. "
            "Do not invent values or evidence. Keep decimal amounts as exact strings, dates as YYYY-MM-DD "
            "after interpreting the actual document context, and account/identifier values as strings preserving every digit. "
            "Choose the working value yourself; reason and verification_status must describe that returned value, "
            "not a rejected candidate. If a usable value remains uncertain, return it with needs_review and explain "
            "the uncertainty in reminder; use null only when no supported working value is available. "
            "OCR and vision transcriptions are fallible readings of the same source, not independent confirmation; "
            "for accounts inspect the complete quoted value and report unresolved digit ambiguity instead of claiming verified. "
            "Evidence with $source_ref is a lossless reference to evidence_sources; use the resolved original source "
            "for citations, never treat a source_ref alone as the source text."
        )
    return (
        "Return JSON only, with object {items:[...]}. "
        "For every input rule preserve id exactly and return status in "
        "pass/fail/needs_review/not_applicable, confidence as a number or null, "
        "reason, reminder, evidence_refs. Independently assess applicability and the rule using authorized source evidence; "
        "the original rule result is a reference, not a required conclusion. "
        "Apply calculated results to the initial judgment according to the source rule; "
        "hypothetical exceptions without evidence cannot negate an established violation. "
        "If applicability or calculation inputs are genuinely missing, identify the specific missing facts. "
        "Use not_applicable only with an explicit rule-and-fact basis for inapplicability. "
        "For a rule requiring all mandatory conditions, an established violation of an applicable mandatory condition "
        "makes the rule fail; other pending checks belong in reminder and cannot erase that violation. "
        "When no violation is established and missing evidence or required external verification prevents a conclusion, "
        "use needs_review, not not_applicable, and identify the specific unresolved condition. "
        "For a grouped rule, evaluate every subrule in rule_result.source_definition.sub_rules "
        "and return subrule_results:[{seq,status,reason,evidence_refs}], using the original seq. "
        "Explain each subrule's applicability and evidence or specific gap, including conditional requirements. "
        "Use the current execution definition; source_definition_original and mapping rows are audit history, "
        "and transferred subrules belong to their designated independent items. "
        "Choose the group status from all applicable requirements, not just the first or matching subrule. "
        "Do not treat unresolved applicable requirements as reminders outside an otherwise passed group. "
        "do not hide hard contradictions or invent evidence."
    )


def _parse_json_answer(answer: str) -> dict[str, Any]:
    text = answer.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0].strip()
    value = json.loads(text)
    if not isinstance(value, dict) or not isinstance(value.get("items"), list):
        raise ValueError("business runtime returned an invalid structured envelope")
    return value


def _safe_json_failure(answer: str, exc: json.JSONDecodeError) -> dict[str, Any]:
    """Describe a parse failure without retaining model text or exception details."""
    encoded = answer.encode("utf-8")
    return {
        "runtime_event": "structured_parse_failed",
        "type": "invalid_json",
        "output_chars": len(answer),
        "output_bytes": len(encoded),
        "output_sha256": hashlib.sha256(encoded).hexdigest(),
        # Positions refer to the exact text passed to json.loads, after the
        # existing whitespace/code-fence handling, not the raw answer offsets.
        "position_basis": "json_text",
        "json_chars": len(exc.doc),
        "position": exc.pos,
        "line": exc.lineno,
        "column": exc.colno,
    }


def _normalize(operation: str, payload: dict[str, Any], result: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(result.get("items"), list):
        raise ValueError("business runtime returned an invalid structured envelope")
    requested = {item["id"]: item for item in payload["items"]}
    returned: dict[str, list[dict]] = {}
    for item in result["items"]:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            returned.setdefault(item["id"], []).append(item)
    output: list[dict[str, Any]] = []
    failures = []
    for item_id, original in requested.items():
        matches = returned.get(item_id, [])
        try:
            if len(matches) != 1:
                raise ValueError("missing_or_duplicate_item")
            if matches[0].get("error"):
                raise ValueError("upstream_item_error")
            candidate = (_FieldItem if operation == "field_resolution"
                         else _SemanticItem if operation == "semantic_match"
                         else _RuleItem).model_validate(matches[0]).model_dump()
            candidate["id"] = item_id
            if operation == "field_resolution":
                doc_code = original.get("doc_code") or item_id.rsplit(":", 1)[0]
                if any(ref.get("doc_code", doc_code) != doc_code for ref in candidate["evidence_refs"]):
                    raise ValueError("wrong_document_reference")
                candidate["value_origin"] = "ai"
                # Never accept a float for a monetary field: precision is already lost.
                definition = original.get("definition") or original.get("field_definition") or {}
                monetary = original.get("data_type") in {"decimal", "amount", "money"} or (isinstance(definition, dict) and (definition.get("type") in {"decimal", "amount", "money"} or definition.get("data_type") in {"decimal", "amount", "money"}))
                if monetary and candidate["value"] is not None:
                    if not isinstance(candidate["value"], str) or not Decimal(candidate["value"]).is_finite():
                        raise ValueError("decimal_string_required")
            output.append(candidate)
        except (ValueError, ValidationError, TypeError, ArithmeticError):
            failures.append(item_id)
            fallback = dict(id=item_id, confidence=None, reason="AI structured item missing or invalid", reminder="本项技术失败，已有值与证据应由调用方保留", evidence_refs=[], error="invalid_item")
            if operation == "field_resolution":
                fallback.update(value=original.get("value", original.get("current_value")), value_origin=original.get("value_origin", "unknown"), verification_status="needs_review")
            elif operation == "semantic_match":
                fallback.update(equal=False, reason="AI 语义判断失败或返回无效")
            else:
                fallback.update(status="needs_review")
            output.append(fallback)
    # Model-written traces are untrusted; only SDK/runtime execution metadata counts.
    return {"items": output, "model_trace": trace, "error": "invalid_items:" + ",".join(failures) if failures else None}



async def run_business_analysis_async(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    if operation not in OPERATIONS:
        return _error_result(f"unsupported business operation: {operation}")
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return _error_result("business payload must contain an items array")
    ids = _item_ids(payload)
    if not ids or len(ids) != len(payload["items"]) or any(not isinstance(item.get("id"), str) or not item["id"] for item in payload["items"]) or len(set(ids)) != len(ids):
        return _error_result("business items require unique nonempty string ids")
    if not settings.ASSISTANT_RUNTIME_URL or not settings.ASSISTANT_RUNTIME_TOKEN:
        return _error_result("OpenCode runtime is not configured")
    trace: list[dict[str, Any]] = []
    answer: str | None = None
    try:
        async with httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT) as client:
            ready = await runtime_readiness(client, settings.ASSISTANT_RUNTIME_URL, settings.ASSISTANT_RUNTIME_TOKEN)
            if not ready.get("ready"):
                return _error_result(f"OpenCode runtime is not ready: {ready.get('code', 'unknown')}")
            response = await client.post(
                f"{settings.ASSISTANT_RUNTIME_URL.rstrip('/')}/runs",
                headers={"Authorization": f"Bearer {settings.ASSISTANT_RUNTIME_TOKEN}"},
                json={
                    "assistant_protocol": ASSISTANT_PROTOCOL,
                    "mode": "business",
                    "operation": operation,
                    "message": "Execute authorized business analysis",
                    "instructions": _business_instructions(operation),
                    "conversation": [],
                    "evidence": [],
                    "business_payload": payload,
                },
                timeout=httpx.Timeout(None, connect=5.0, write=10.0, pool=10.0),
            )
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                warning_trace = _safe_runtime_warning(event)
                if warning_trace:
                    trace.append(warning_trace)
                if event.get("event") == "model_trace" and isinstance(event.get("trace"), dict):
                    trace.append(event["trace"])
                if event.get("event") == "assistant_result":
                    structured = event.get("structured")
                    if isinstance(structured, dict):
                        return _normalize(operation, payload, structured, trace)
                    answer = event.get("answer") if isinstance(event.get("answer"), str) else None
            if not answer:
                return dict(_error_result("OpenCode runtime returned no structured result"), model_trace=trace)
            return _normalize(operation, payload, _parse_json_answer(answer), trace)
    except json.JSONDecodeError as exc:
        if answer is not None:
            trace.append(_safe_json_failure(answer, exc))
        return dict(_error_result("business AI execution failed: JSONDecodeError"), model_trace=trace)
    except (httpx.HTTPError, ValueError) as exc:
        return dict(_error_result(f"business AI execution failed: {exc.__class__.__name__}"), model_trace=trace)
    except Exception:
        return _error_result("business AI execution failed")


def run_business_analysis(operation: str, payload: dict) -> dict:
    """Synchronously execute one structured business analysis through OpenCode."""
    if operation not in OPERATIONS:
        return _error_result(f"unsupported business operation: {operation}")
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(run_business_analysis_async(operation, payload))
    with ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(lambda: asyncio.run(run_business_analysis_async(operation, payload))).result()

