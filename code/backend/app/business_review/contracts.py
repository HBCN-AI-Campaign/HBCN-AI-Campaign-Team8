from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RULESET_VERSION = "hsbc-v2-20261013.review-17"
Verdict = Literal["pass", "fail", "pending", "not_applicable"]


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    ref: str
    doc_code: str
    field: str
    value: Any
    file: str | None = None
    page: int = Field(default=1, ge=1)
    bbox: list[float] | None = None
    quote: str = ""
    confidence: float | None = Field(default=None, ge=0, le=1)
    verification: Literal["unknown", "ocr", "gold_manual", "reviewer"] = "unknown"

    @field_validator("bbox")
    @classmethod
    def normalized_box(cls,value):
        if value is None:return value
        if len(value)!=4 or not (0<=value[0]<value[2]<=1 and 0<=value[1]<value[3]<=1):
            raise ValueError("bbox must be a normalized non-empty rectangle")
        return value

    def usable(self, *, allow_gold: bool = False) -> bool:
        located = bool(self.file and self.page and (self.bbox or self.quote.strip()))
        return located and (
            self.verification == "reviewer"
            or (allow_gold and self.verification == "gold_manual")
            or (self.verification == "ocr" and self.confidence is not None and self.confidence >= .90)
        )


class ReviewDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_code: str
    type_code: str
    file_sha256: str | None = None
    page_count: int | None = Field(default=None, ge=1)
    fields: dict[str, Any] = Field(default_factory=dict)
    sources: dict[str, Evidence] = Field(default_factory=dict)


class FacilityTermsAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "needs_review"] = "needs_review"
    issues: list[str] = Field(default_factory=list)
    facility: str | None = None
    schedule: str | None = None
    mapping_version: str | None = None
    mapping_method: str | None = None
    permitted_currencies: list[str] | None = None
    scope_refs: list[str] = Field(default_factory=list)
    clauses: dict[str, list[str]] = Field(default_factory=dict)


class FacilityAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready","needs_review"] = "needs_review"
    issues: list[str] = Field(default_factory=list)
    borrower: str | None = None
    facility: str | None = None
    limit_amount: str | None = None
    limit_currency: str | None = None
    comparison: str | None = None
    association_method: str | None = None
    proposal_digest: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    terms: FacilityTermsAssessment | None = None


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_code: str
    business_date: date
    ruleset: str = RULESET_VERSION
    documents: list[ReviewDocument]
    # Gold only belongs to offline evaluation; the production adapter always sets False.
    allow_gold: bool = False
    material_revision: int = Field(default=0, ge=0)
    decision_release_sha256: str | None = Field(default=None,pattern=r"^[0-9a-f]{64}$")
    facility_assessment: FacilityAssessment | None = None

    @property
    def digest(self) -> str:
        raw = json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    rule_id: str
    name: str
    group: str
    rule_source: str
    status: Verdict
    reason: str
    lane: Literal["rule", "decision", "llm", "human"] = "rule"
    route: Literal["facts", "semantic", "external", "none"] = "none"
    evidence: list[Evidence] = Field(default_factory=list)
    # Retain deterministic verdict even when an authorized reviewer disposes it.
    original_status: Verdict | None = None
    model_version: str | None = None
    model_release_sha256: str | None = Field(default=None,pattern=r"^[0-9a-f]{64}$")
    probability: float | None = None
    notes: list[str] = Field(default_factory=list)


class ReviewReport(BaseModel):
    input_digest: str
    ruleset: str
    task_code: str
    business_date: date
    findings: list[Finding]
    counts: dict[str, int]
    ready_to_complete: bool
    trace: list[str] = Field(default_factory=list)


def summarize(snapshot: Snapshot, findings: list[Finding], trace: list[str] | None = None) -> ReviewReport:
    counts = {k: sum(f.status == k for f in findings) for k in ("pass", "fail", "pending", "not_applicable")}
    return ReviewReport(
        input_digest=snapshot.digest, ruleset=snapshot.ruleset, task_code=snapshot.task_code,
        business_date=snapshot.business_date, findings=findings, counts=counts,
        ready_to_complete=bool(findings) and counts["fail"] == 0 and counts["pending"] == 0
        and counts["pass"] > 0, trace=trace or [],
    )
