"""Versioned mechanical checks; never an OCR accuracy or legal-quality score.

Uncertain extraction requires a credentialed human review of the exact source,
parsed units and report. Invalid/lossy output cannot be approved by this route.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

POLICY_VERSION = "document-quality-v3"


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _severely_low_ocr_confidence(page):
    blocks = page.get("extraction", {}).get("ocr_blocks", [])
    scores = [block.get("score") for block in blocks if isinstance(block, dict)
        and isinstance(block.get("score"), (int, float)) and 0 <= block["score"] <= 1]
    if len(scores) < 10:
        return False
    below_08 = sum(score < 0.8 for score in scores)
    below_05 = sum(score < 0.5 for score in scores)
    return below_05 >= 5 and below_08 / len(scores) >= 0.25


def assess_pages(pages):
    blockers, reviews, units = [], [], []
    if not pages or len(pages) > 2000:
        blockers.append("invalid_unit_count")
    indexable_units = 0
    for index, page in enumerate(pages):
        text = page.get("text")
        if not isinstance(text, str):
            reviews.append("invalid_text_type")
            units.append({"index": index, "page": page.get("page"), "section": page.get("section"),
                "characters": None, "replacement_characters": None, "invalid_controls": None,
                "method": page.get("extraction", {}).get("method", "native_unknown"),
                "review_reasons": ["invalid_text_type"], "retrieval_action": "exclude"})
            continue
        controls = sum(unicodedata.category(char) in {"Cc", "Cs"} and char not in "\n\r\t\f" for char in text)
        replacements = text.count("\ufffd")
        reasons = []
        if not text.strip():
            reasons.append("empty_unit")
        if replacements or controls:
            reasons.append("lossy_or_invalid_text")
        if page.get("extraction", {}).get("method") in {
            "ocr_service", "vision_ocr", "ocr_unknown", "hsbc_cloud_paddle_ocr"
        }:
            reasons.append("ocr_requires_source_comparison")
        if not page.get("extraction", {}).get("method"):
            reasons.append("extraction_provenance_missing")
        if any(unicodedata.category(char) == "Co" for char in text) or re.search(r"\(cid:\d+\)", text):
            reasons.append("unmapped_glyphs")
        if _severely_low_ocr_confidence(page):
            reasons.append("low_ocr_confidence_page_excluded")
        reasons.extend(page.get("extraction", {}).get("review_reasons", []))
        reviews.extend(reasons)
        excluded = any(reason in {"empty_unit", "lossy_or_invalid_text", "unmapped_glyphs", "low_ocr_confidence_page_excluded"}
            for reason in reasons)
        if not excluded:
            indexable_units += 1
        units.append({"index": index, "page": page.get("page"), "section": page.get("section"),
            "characters": len(text), "replacement_characters": replacements, "invalid_controls": controls,
            "method": page.get("extraction", {}).get("method", "native_unknown"), "review_reasons": sorted(set(reasons)),
            "retrieval_action": "exclude" if excluded else "include_with_warning" if reasons else "include"})
    if not indexable_units:
        blockers.append("no_indexable_text")
    report = {"policy_version": POLICY_VERSION, "parsed_sha256": digest(pages), "unit_count": len(pages),
        "status": "quarantined" if blockers else "quality_review" if reviews else "mechanically_checked",
        "blockers": sorted(set(blockers)), "review_reasons": sorted(set(reviews)), "units": units,
        "limits": ["not_ocr_accuracy", "not_source_completeness_proof", "not_legal_approval",
                   "low_ocr_confidence_threshold_is_not_calibrated_accuracy"]}
    report["report_sha256"] = digest(report)
    return report


class QualityReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_parsed_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_report_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approve", "reject"]
    verified_units: list[int] = Field(max_length=2000)
    reason: Literal["source_compared", "incomplete", "incorrect", "unreadable"]


def approval_matches(row, report):
    approval = row["provenance"].get("quality_approval", {})
    return (approval.get("policy_version") == POLICY_VERSION and approval.get("source_sha256") == row["sha256"]
        and approval.get("parsed_sha256") == report["parsed_sha256"]
        and approval.get("report_sha256") == report["report_sha256"]
        and approval.get("decision") == "approve" and report["status"] == "quality_review")
