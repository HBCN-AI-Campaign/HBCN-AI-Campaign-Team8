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
import re
import time
from uuid import uuid4
from urllib.parse import urlsplit
from typing import Any, Literal
from decimal import Decimal
from datetime import date, datetime
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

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
    value: Any
    verification_status: Literal["verified", "needs_review", "missing", "conflict", "unreadable"]


class _RuleItem(_ResultItem):
    status: Literal["pass", "fail", "needs_review", "not_applicable"]
    review_issue: Literal["missing_evidence", "complex_reasoning"] | None = None
    summary_issue_key: str | None = None
    summary_issue_reason: str | None = None
    risk_level: Literal["high", "medium", "low"] | None = None
    risk_reason: str | None = None
    related_fields: list[dict[str, Any]] = Field(default_factory=list)
    subrule_results: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator('summary_issue_key', 'summary_issue_reason', mode='before')
    @classmethod
    def optional_summary_text(cls, value):
        # Display metadata must not invalidate an otherwise usable verdict.
        return value.strip() or None if isinstance(value, str) else None


OPERATIONS = {"field_resolution", "rule_review"}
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
    if operation == "field_resolution":
        return (
            "Return JSON only, with object {items:[...]}. "
            "For every input item preserve id exactly and return value (null when not found), "
            "value_origin='ai', verification_status in verified/needs_review/missing/conflict/unreadable, "
            "confidence as a number or null, reason, reminder, evidence_refs. "
            "evidence_refs must be an array of objects, never string citation ids: "
            "[{doc_code: the actual authorized source document code, page: real page number or null, "
            "text: a verbatim source excerpt, bbox: actual coordinates or null}]. "
            "When documents[].ocr_cell_sources is supplied, use its actual page/block_id/element_id/cell_id "
            "in evidence_refs for the cell you actually cite, especially for repeated amounts or names. "
            "Select the cell by the document meaning and its row/col/context, never just the first text match. "
            "Quote that cell's literal OCR text; optional text_range is a zero-based [start,end) range in that raw cell text. "
            "Never invent source IDs or copy an OCR cell identity onto a different visual transcription. "
            "Keep real page/text/BBox without inventing them; missing BBox does not prevent a value. "
            "Ordinary field items may cite only their own doc_code. For an aggregate item that explicitly declares "
            "allowed_document_codes, references may span those codes only where they also occur in payload.documents; "
            "each reference must identify its actual source doc_code, never the aggregate item's placeholder. "
            "Empty references are allowed when unavailable; "
            "explain the gap separately, without withholding an otherwise supported working value. "
            "Do not invent values or evidence. Keep decimal amounts as exact strings, dates as YYYY-MM-DD "
            "after interpreting the actual document context, and account/identifier values as strings preserving every digit. "
            "Choose the working value yourself; reason and verification_status must describe that returned value, "
            "not a rejected candidate. If a usable value remains uncertain, return it with needs_review and explain "
            "the uncertainty in reminder; use null only when no supported working value is available. "
            "OCR and vision reports are fallible readings of the same source, not independent votes; "
            "for accounts inspect the complete quoted value and report unresolved digit ambiguity instead of claiming verified. "
            "Evidence with $source_ref is a lossless reference to evidence_sources; use the resolved original source "
            "for citations, never treat a source_ref alone as the source text. "
            "Interpret selections using the field meaning, form instructions and the spatial relation of marks to labels; "
            "decide whether the group is single-choice, multiple-choice or a combination. Printed alternatives and "
            "an older report's omission do not contradict a visible selection; unselected alternatives need not be crossed out. "
            "Judge the concrete observations yourself rather than requiring reports to agree or preferring the newest report. "
            "Use verified when the supplied evidence supports the field reading; human or second-model confirmation is not "
            "a prerequisite. Use needs_review for a specific unresolved ambiguity affecting that reading. "
            "Assess verification within the requested field's definition: extracting a contractual mechanism does not "
            "require the transaction-specific dates or proof of execution that a later review may need. Keep extraction "
            "separate from pricing, performance and compliance; a supported formula does not need its final calculated rate. "
            "Put interpretation in reason; copy evidence text without added headings, numbering, translations or mark descriptions. "
            "Normalize a numeric date to ISO only when the actual source or its documented context resolves "
            "day/month order; language, today's date or a plausible transaction sequence alone is not that evidence. "
            "Otherwise preserve the literal date as a needs_review working value and state the unresolved order. "
            "For SWIFT/BIC, account numbers and legal names, common bank codes, naming conventions and external "
            "knowledge do not repair unreadable source characters; keep supported readings and specific uncertainty. "
            "Preserve source numbering, duplicates and hierarchy separately from array order; do not renumber "
            "the source or silently omit rows. For rows follow the provided row_schema and column definitions, "
            "keeping each source clause, condition and its references in its own row rather than replacing "
            "the collection with a few thematic summaries. Never expand a summary into invented verbatim clauses."
        )
    return (
        "Submit object {items:[...]} through the submit_business_review_result tool; "
        "do not return the rule results as ordinary assistant text. "
        "For every input rule preserve id exactly and return status in "
        "pass/fail/needs_review/not_applicable, confidence as a number or null, "
        "reason, reminder, evidence_refs. "
        "For original-document evidence_refs return objects with doc_code, page and literal text. "
        "When citing a supplied named field, include its actual field_key; this lets the server recheck "
        "that field's selected original cell instead of guessing between repeated values. "
        "Alternatively carry the actual block_id/element_id/cell_id/text_range from the supplied source "
        "you cite. Do not invent selectors or reuse another field/document's locator. "
        "Batch the independent field comparisons: use already supplied facts directly, do not re-read them "
        "or call tools once per rule. Share any necessary source lookup across related items. "
        "For needs_review return review_issue='missing_evidence' when material, facts, standards or required "
        "external verification are missing; a stronger model cannot supply those. "
        "Use review_issue='complex_reasoning' only when the necessary facts are available but a specific "
        "difficult semantic or multi-clause reasoning issue remains unresolved; explain that issue in reason. "
        "Otherwise review_issue=null. Technical or output-format failures are not complex reasoning. "
        "For needs_review with missing_evidence caused solely by one missing source or fact, optionally return "
        "summary_issue_key and summary_issue_reason. Use the same key only for the exact same missing source/fact "
        "and applicable scope across checks; include the real document identity (or missing document type), "
        "missing field/basis and transaction scope in the key. Keys must be stable across separate rule requests: "
        "never include the current rule ID or a generic key such as missing_data. Return both fields together. "
        "Write summary_issue_reason as one concise Chinese sentence stating what is missing and that the affected "
        "checks cannot yet be completed, without a rule-specific explanation or changing any per-rule judgment. A missing sanctions list "
        "is different from a missing bank-country field; two missing fields are different causes. "
        "Do not provide these fields for fail, independent amount/entity contradictions, multiple independent gaps, "
        "or uncertain common causes; use null instead. Never merge across payments or hide another risk. "
        "Write user-facing reason in concise Chinese: start with a clear conclusion, then the key difference or gap; one or two short sentences stating the key fact "
        "and conclusion, normally within 80 Chinese characters. "
        "Write reminder as one short actionable next step, normally within 50 Chinese characters, or empty when none is needed. "
        "These are writing targets, not truncation limits: retain necessary amounts, dates and material contradictions. "
        "Put full source quotations, document codes and page references in evidence_refs instead of repeating them in reason. "
        "Quote source text verbatim: do not translate, paraphrase, join separated passages, or insert ellipsis/truncation markers. "
        "Each subrule must cite its own supporting source; reuse the same exact source sentence when it also supports the group, "
        "rather than rewriting or shortening that quotation. A source_ref or model-written URL alone is not a source receipt. "
        "For an external RAG or Pkulaw source use {external_source_ref: the server-returned ID, page: the returned page or null, "
        "text: a verbatim excerpt}; do not use a local doc_code for it. A retrieved passage or law article is not the full document. "
        "Provider metadata about legal validity does not itself verify current applicability. "
        "A completed lookup is not proof that the required policy, list or verification basis was obtained. "
        "Assess whether the returned content supports this specific requirement and its applicable scope; "
        "document country fields alone do not establish sanctions clearance. Use the existing authorized tools "
        "autonomously when further evidence is needed, sharing lookups across related items. If the actual basis "
        "remains unavailable or irrelevant, state that specific gap rather than claiming verification succeeded. "
        "Do not narrate how the original judgment was corrected or repeat the same explanation in reminder; "
        "keep unrelated concerns in their own rule. Independently assess applicability and the rule using authorized source evidence; "
        "the original rule result is a reference, not a required conclusion. "
        "Compare the same business concept and scope before treating different text or numbers as a violation. "
        "A limit's denomination is not the list of permitted utilization currencies; use the applicable product's "
        "currency clause and preserve any unresolved product or borrower association. Country names in different "
        "languages or conventional forms may denote the same country; distinguish the document roles and "
        "do not conflate a vessel's flag with the goods' country of departure. Compare prices on the stated "
        "currency and unit basis, showing any conversion and residual difference at the source precision; "
        "do not invent a tolerance, tax basis or exchange rate. A payment term or credit period does not alone "
        "establish the settlement channel or the lender's disbursement method. A missing extracted scalar "
        "does not prove the source has no clause: consult the supplied clauses or authorized evidence, "
        "keeping conditional borrower/product requirements separate rather than selecting the first one. "
        "Keep evidentiary certainty consistent across reason, subrule_results and risk_reason: a possible "
        "explanation does not become an established fact in a subrule or risk label. When equality is required, "
        "distinguish exact equality, compatibility with the displayed precision and an unexplained residual; "
        "judge which the current source rule actually permits without silently replacing its standard. "
        "When the current rule allows a comparison at the documents' displayed precision, use that precision "
        "and the corroborating quantity and stated total; do not invent a requirement for a separate rounding-policy "
        "certificate. Keep unexplained differences and contrary price-basis evidence visible. Calculations belong "
        "in reason; evidence_refs must quote the actual input passages, not a reformatted number or computed result. "
        "Reference data explicitly supplied in the current versioned rule definition may support reasoning; "
        "identify its source and scope in reason when relevant. It is rule context, not a client-original excerpt "
        "or a completed external lookup: do not place a calendar summary, bare URL or invented document code "
        "in evidence_refs for it. Cite the actual transaction date/currency source there and preserve the rule version. "
        "Apply calculated results to the initial judgment according to the source rule; "
        "hypothetical exceptions without evidence cannot negate an established violation. "
        "If applicability or calculation inputs are genuinely missing, identify the specific missing facts. "
        "Use not_applicable only with an explicit rule-and-fact basis for inapplicability. "
        "First distinguish an untriggered conditional comparison from missing evidence required by an applicable rule. "
        "Interpret each document's role and the current rule's scope; a list of document types or fields does not "
        "by itself require every document to exist or carry an order number, cross-reference, bank country or goods value. "
        "Compare references and values actually applicable to the transaction, keeping genuine conflicting or unresolved "
        "references visible. Before concluding that a cross-document comparison is untriggered, examine the authorized "
        "body text of the current group's relevant documents, not only their extracted identifier fields. "
        "An NA or blank reference in one document does not establish that another document contains no reference. "
        "For each reference actually found, compare the cited identifier with that target document's corresponding "
        "identifier and cite both sides; different document types need not share their own identifiers. "
        "Unread or unavailable relevant text is not evidence that no reference exists; state the specific evidence gap "
        "if it prevents this applicable check, without inventing a missing document or suppressing a mismatch. "
        "Do not turn absence of an inapplicable comparison field into a universal missing-document "
        "requirement. If the current rule explicitly requires that document or value, preserve the requirement and "
        "state the real gap; do not waive it or choose not_applicable merely because the evidence is absent. "
        "For a rule requiring all mandatory conditions, an established violation of an applicable mandatory condition "
        "makes the rule fail; other pending checks belong in reminder and cannot erase that violation. "
        "When no violation is established and missing evidence or required external verification prevents a conclusion, "
        "use needs_review, not not_applicable, and identify the specific unresolved condition. "
        "For every rule with rule_result.source_definition.sub_rules, including a numbered rule with exactly one subrule, "
        "evaluate every listed subrule "
        "and return subrule_results:[{seq,status,reason,evidence_refs}], using the original seq. "
        "A top-level reason is not a substitute for that array; return the single subrule explicitly too. "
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


_LAW_RECEIPT_TOOLS = frozenset({"pkulaw-law-search_search_article", "pkulaw-law-search_get_article",
                                "pkulaw-law-search_search_laws", "pkulaw-law-search_search_law_articles"})
_LAW_METADATA_FIELDS = ("gid", "title", "doc_no", "timeliness", "effectiveness",
                        "issue_department", "issue_date", "implementation_date", "lib")
_PUBLIC_FX_TOOL = "read_public_fx_reference"
_PUBLIC_FX_SCOPE_NOTE = "公开中间价参考；非本笔银行适用价、主体对应或可用余额证明。"
_PUBLIC_FX_METADATA_FIELDS = ("rate_type", "rate_date", "requested_business_date", "base_currency",
                              "quote_currency", "base_units", "quote_units", "source_pair",
                              "source_sha256", "retrieved_at", "source_locator", "scope_note")


def _public_fx_source_valid(source: dict[str, Any]) -> bool:
    metadata = source.get("provider_metadata")
    if (source.get("scope") != "public_fx" or source.get("source_type") != "cfets_public_reference"
            or source.get("page") is not None or not isinstance(metadata, dict)
            or not all(isinstance(metadata.get(key), str) for key in _PUBLIC_FX_METADATA_FIELDS)):
        return False
    rate_date, pair = metadata["rate_date"], metadata["source_pair"]
    match = re.fullmatch(r"(?:(\d+))?([A-Z]{3})/([A-Z]{3})", pair)
    if (not re.fullmatch(r"\d{4}-\d{2}-\d{2}", rate_date)
            or rate_date != metadata["requested_business_date"] or match is None
            or metadata["rate_type"] != "public_reference"
            or metadata["scope_note"] != _PUBLIC_FX_SCOPE_NOTE
            or not re.fullmatch(r"[a-f0-9]{64}", metadata["source_sha256"])
            or not re.fullmatch(r"records\[\d+\]\.values\[(\d+)\] with data\.head\[\1\]", metadata["source_locator"])):
        return False
    units, base, quote = match.groups()
    if (base == quote or "CNY" not in (base, quote)
            or (base, quote) != (metadata["base_currency"], metadata["quote_currency"])):
        return False
    for key in ("base_units", "quote_units"):
        if not re.fullmatch(r"\d+(?:\.\d+)?", metadata[key]) or Decimal(metadata[key]) <= 0:
            return False
    if Decimal(metadata["base_units"]) != Decimal(units or "1"):
        return False
    try:
        date.fromisoformat(rate_date)
        acquired = datetime.fromisoformat(metadata["retrieved_at"].replace("Z", "+00:00"))
        if acquired.tzinfo is None:
            return False
    except (ValueError, TypeError):
        return False
    url = ("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew"
           f"?startDate={rate_date}&endDate={rate_date}&currency=&pageNum=1&pageSize=10")
    excerpt = (f"CFETS人民币汇率中间价 {rate_date}：{metadata['base_units']} {base} = "
               f"{metadata['quote_units']} {quote}。{_PUBLIC_FX_SCOPE_NOTE}")
    return (source.get("source_url") == url and source.get("reader_url") == url
            and source.get("excerpt") == excerpt
            and source.get("document_id") == f"cfets:{rate_date}:{pair}"
            and source.get("document") == f"CFETS人民币汇率中间价 {rate_date} {pair}")


def _law_source_url_valid(value: Any) -> bool:
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        return (parsed.scheme == "https" and (host == "pkulaw.com" or host.endswith(".pkulaw.com"))
                and parsed.username is None and parsed.password is None and parsed.port in (None, 443))
    except ValueError:
        return False


def _external_source_scope_valid(source: dict[str, Any], grant=None) -> bool:
    tool = source.get("tool_name")
    if tool == "rag_search":
        if grant is not None:
            from .assistant_review_knowledge import grant_hash
            if not isinstance(grant, dict) or grant.get('snapshot_hash') != grant_hash(grant):
                return False
            library = source.get('library')
            entry = grant.get('libraries', {}).get(library, {})
            return (source.get('scope') in {'business_rules', 'law', 'project_design'}
                and entry.get('status') == 'available' and source.get('owner_id') == entry.get('owner_id')
                and (library != 'personal' or type(grant.get('actor_id')) is int
                     and type(source.get('owner_id')) is int
                     and source.get('owner_id') == grant['actor_id'])
                and any(doc['document_id'] == source.get('document_id')
                        and doc['content_sha256'] == source.get('content_sha256')
                        and doc['scope'] == source.get('scope') for doc in entry.get('documents', [])))
        return source.get("scope") == "business_rules"
    if tool == _PUBLIC_FX_TOOL:
        return _public_fx_source_valid(source)
    if not isinstance(tool, str) or tool not in _LAW_RECEIPT_TOOLS:
        return False
    metadata = source.get("provider_metadata")
    return (source.get("scope") == "law" and source.get("source_type") == "pkulaw"
            and source.get("page") is None and isinstance(metadata, dict)
            and all(isinstance(metadata.get(key), str) for key in _LAW_METADATA_FIELDS)
            and bool(metadata["gid"].strip()) and bool(metadata["title"].strip())
            and source.get("document_id") == "pkulaw:" + metadata["gid"]
            and source.get("document") == metadata["title"]
            and all(_law_source_url_valid(source.get(key)) for key in ("source_url", "reader_url")))


def _external_sources(payload: dict[str, Any], trace: list[dict[str, Any]], request_id: str | None) -> dict[str, Any]:
    """Read only authenticated runtime traces, bound to this adapter request.

    The nonce correlates replies; the existing runtime token authenticates them.
    Model-written result fields never enter this receipt path.
    """
    if not request_id:
        return {}
    envelopes = [row for row in trace if row.get("runtime_event") == "external_source_receipts"]
    if len(envelopes) != 1:
        return {}
    receipt = envelopes[0]
    if (type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 1
            or receipt.get("request_id") != request_id
            or any(type(receipt.get(key)) is not type(payload.get(key)) or receipt.get(key) != payload.get(key)
                   for key in ("task_id", "task_version"))):
        return {}
    run_id = receipt.get("run_id")
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
        return {}
    sources, lookups = receipt.get("sources"), receipt.get("lookups")
    if not isinstance(sources, list) or not isinstance(lookups, list):
        return {}
    calls = {(row["tool_name"], row["tool_call_id"]) for row in lookups if isinstance(row, dict)
             and isinstance(row.get("tool_name"), str)
             and row["tool_name"] in {"rag_search", _PUBLIC_FX_TOOL, *_LAW_RECEIPT_TOOLS}
             and row.get("status") == "completed" and isinstance(row.get("tool_call_id"), str)
             and row["tool_call_id"].strip()}
    accepted, seen, duplicates = {}, set(), set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        ref, text, page = source.get("source_ref"), source.get("excerpt"), source.get("page")
        if not isinstance(ref, str):
            continue
        if ref in seen:
            duplicates.add(ref)
        seen.add(ref)
        if (not re.fullmatch(r"EXT-" + run_id + r"-[1-9][0-9]*", ref)
                or not _external_source_scope_valid(source, payload.get('review_knowledge')) or source.get("status") != "completed"
                or not isinstance(source.get("tool_call_id"), str)
                or (source["tool_name"], source["tool_call_id"]) not in calls
                or not isinstance(source.get("document_id"), str) or not source["document_id"].strip()
                or not isinstance(source.get("document"), str)
                or not isinstance(text, str) or not text.strip()
                or "page" not in source or (page is not None and (type(page) is not int or page < 1))
                or source.get("text_sha256") != hashlib.sha256(text.encode("utf-8")).hexdigest()
                or source.get("content_scope") != "excerpt" or source.get("is_full_text") is not False
                or type(source.get("excerpt_start")) is not int or source["excerpt_start"] != 0
                or type(source.get("excerpt_end")) is not int or source["excerpt_end"] != len(text)
                or source.get("range_unit") != "unicode_codepoints"
                or type(source.get("truncated")) is not bool
                or any(source.get(key) is not None and not isinstance(source[key], str)
                       for key in ("source_url", "reader_url"))):
            continue
        accepted[ref] = source
    return {key: source for key, source in accepted.items() if key not in duplicates}


def _normalize(operation: str, payload: dict[str, Any], result: dict[str, Any], trace: list[dict[str, Any]], *, request_id: str | None = None) -> dict[str, Any]:
    if not isinstance(result.get("items"), list):
        raise ValueError("business runtime returned an invalid structured envelope")
    requested = {item["id"]: item for item in payload["items"]}
    returned: dict[str, list[dict]] = {}
    for item in result["items"]:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            returned.setdefault(item["id"], []).append(item)
    output: list[dict[str, Any]] = []
    failures = []
    diagnostics = []
    for item_id, original in requested.items():
        matches = returned.get(item_id, [])
        try:
            if len(matches) != 1:
                raise ValueError("missing_or_duplicate_item")
            if matches[0].get("error"):
                raise ValueError("upstream_item_error")
            candidate = (_FieldItem if operation == "field_resolution" else _RuleItem).model_validate(matches[0]).model_dump()
            candidate["id"] = item_id
            if operation == "field_resolution":
                doc_code = original.get("doc_code") or item_id.rsplit(":", 1)[0]
                allowed = {doc_code}
                if isinstance(original.get('allowed_document_codes'), list):
                    authorized = {doc.get('doc_code') for doc in payload.get('documents', [])
                                  if isinstance(doc, dict) and isinstance(doc.get('doc_code'), str)}
                    allowed = {code for code in original['allowed_document_codes']
                               if isinstance(code, str)} & authorized
                if any(ref.get("doc_code", doc_code) not in allowed for ref in candidate["evidence_refs"]):
                    raise ValueError("wrong_document_reference")
                candidate["value_origin"] = "ai"
                # Never accept a float for a monetary field: precision is already lost.
                definition = original.get("definition") or original.get("field_definition") or {}
                monetary = original.get("data_type") in {"decimal", "amount", "money"} or (isinstance(definition, dict) and (definition.get("type") in {"decimal", "amount", "money"} or definition.get("data_type") in {"decimal", "amount", "money"}))
                if monetary and candidate["value"] is not None:
                    if not isinstance(candidate["value"], str) or not Decimal(candidate["value"]).is_finite():
                        raise ValueError("decimal_string_required")
            output.append(candidate)
        except (ValueError, ValidationError, TypeError, ArithmeticError) as exc:
            failures.append(item_id)
            diagnostic = {"runtime_event": "structured_item_invalid", "item_id": item_id}
            if isinstance(exc, ValidationError):
                # Pydantic messages/input/context may contain material text.
                # Keep only our declared field names and built-in error types.
                fields = (_FieldItem if operation == "field_resolution" else _RuleItem).model_fields
                errors = {(error["loc"][0], error["type"]) for error in exc.errors(
                    include_url=False, include_context=False, include_input=False)
                    if error["loc"] and error["loc"][0] in fields}
                diagnostic.update(type="schema_validation", fields=[
                    {"field": field, "type": error_type} for field, error_type in sorted(errors)])
            elif not matches:
                diagnostic["type"] = "missing_item"
            elif len(matches) != 1:
                diagnostic["type"] = "duplicate_item"
            elif matches[0].get("error"):
                diagnostic["type"] = "upstream_item_error"
            else:
                diagnostic["type"] = (exc.args[0] if isinstance(exc, ValueError) and exc.args
                    and exc.args[0] in {"wrong_document_reference", "decimal_string_required"}
                    else type(exc).__name__)
            diagnostics.append(diagnostic)
            fallback = dict(id=item_id, confidence=None, reason="AI structured item missing or invalid", reminder="本项技术失败，已有值与证据应由调用方保留", evidence_refs=[], error="invalid_item")
            if operation == "field_resolution":
                fallback.update(value=original.get("value", original.get("current_value")), value_origin=original.get("value_origin", "unknown"), verification_status="needs_review")
            else:
                fallback.update(status="needs_review")
            output.append(fallback)
    # Model-written traces are untrusted; only SDK/runtime execution metadata counts.
    return {"items": output, "model_trace": [*trace, *diagnostics],
            "external_sources": _external_sources(payload, trace, request_id),
            "error": "invalid_items:" + ",".join(failures) if failures else None}



async def run_business_analysis_async(operation: str, payload: dict[str, Any], *, model: str | None = None) -> dict[str, Any]:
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
    request_id = uuid4().hex
    answer: str | None = None
    from .privacy.projection import Projection, enabled as privacy_enabled
    privacy = None
    if privacy_enabled(payload):
        from .privacy.projection import save_projection
        task_info = payload.get('task') or {}
        privacy = Projection(payload.get('task_id') or task_info.get('task_code') or 'review').collect(payload)
        save_projection(request_id, privacy)
        trace.append({'operation': operation, 'runtime_event': 'privacy_projection', **privacy.receipt})
    transmitted_payload = privacy.project(payload) if privacy else payload
    try:
        knowledge = None
        if operation == 'rule_review' and payload.get('review_knowledge') is not None:
            from .assistant_review_knowledge import review_knowledge_config
            knowledge = review_knowledge_config(payload['review_knowledge'])
        async with httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT) as client:
            ready = await runtime_readiness(client, settings.ASSISTANT_RUNTIME_URL, settings.ASSISTANT_RUNTIME_TOKEN)
            if not ready.get("ready"):
                return _error_result(f"OpenCode runtime is not ready: {ready.get('code', 'unknown')}")
            request = client.build_request(
                'POST',
                f"{settings.ASSISTANT_RUNTIME_URL.rstrip('/')}/runs",
                headers={"Authorization": f"Bearer {settings.ASSISTANT_RUNTIME_TOKEN}"},
                json={
                    "assistant_protocol": ASSISTANT_PROTOCOL,
                    "mode": "business",
                    "business_request_id": request_id,
                    "operation": operation,
                    **({"model": model} if model else {}),
                    "message": "Execute authorized business analysis",
                    "instructions": _business_instructions(operation),
                    "conversation": [],
                    "evidence": [],
                    "business_payload": transmitted_payload,
                    **({'privacy': {'scope': privacy.scope, 'values': privacy.values}} if privacy else {}),
                    **({'knowledge': knowledge} if knowledge is not None else {}),
                },
                timeout=httpx.Timeout(None, connect=5.0, write=10.0, pool=10.0),
            )
            capacity_rejections = 0
            capacity_wait_seconds = 0.0
            while True:
                admission_started = time.perf_counter()
                response = await client.send(request)
                # This exact runtime response occurs before session creation.
                # Unknown errors/disconnections keep the original single-send
                # failure behavior; they must not cause a duplicate paid run.
                busy = (response.status_code == 429
                        and response.content == b'{"detail":"Assistant runtime is busy"}')
                if not busy:
                    break
                capacity_rejections += 1
                await response.aclose()
                await asyncio.sleep(2)
                capacity_wait_seconds += time.perf_counter() - admission_started
            if capacity_rejections:
                trace.append({'operation': operation, 'runtime_event': 'capacity_wait',
                    'rejections': capacity_rejections,
                    'seconds': round(capacity_wait_seconds, 6)})
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                if privacy:
                    event = privacy.transform(event, restore=True)
                warning_trace = _safe_runtime_warning(event)
                if warning_trace:
                    trace.append(warning_trace)
                if event.get("event") == "model_trace" and isinstance(event.get("trace"), dict):
                    trace.append(event["trace"])
                if event.get("event") == "assistant_result":
                    structured = event.get("structured")
                    if isinstance(structured, dict):
                        if privacy:
                            structured = privacy.transform(structured, restore=True)
                        return _normalize(operation, payload, structured, trace, request_id=request_id)
                    answer = event.get("answer") if isinstance(event.get("answer"), str) else None
            if not answer:
                return dict(_error_result("OpenCode runtime returned no structured result"), model_trace=trace)
            return _normalize(operation, payload, _parse_json_answer(privacy.transform(answer, restore=True) if privacy else answer), trace, request_id=request_id)
    except json.JSONDecodeError as exc:
        if answer is not None:
            trace.append(_safe_json_failure(answer, exc))
        return dict(_error_result("business AI execution failed: JSONDecodeError"), model_trace=trace)
    except (httpx.HTTPError, ValueError) as exc:
        return dict(_error_result(f"business AI execution failed: {exc.__class__.__name__}"), model_trace=trace)
    except Exception:
        return _error_result("business AI execution failed")


def run_business_analysis(operation: str, payload: dict, *, model: str | None = None) -> dict:
    """Synchronously execute one structured business analysis through OpenCode."""
    if operation not in OPERATIONS:
        return _error_result(f"unsupported business operation: {operation}")
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(run_business_analysis_async(operation, payload, model=model))
    with ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(lambda: asyncio.run(run_business_analysis_async(operation, payload, model=model))).result()

