"""Versioned machine-stage schemas owned by RAG, never supplied by document text."""
from __future__ import annotations

import hashlib
import json

MACHINE_PROTOCOL = 1
STAGES = ("plan", "assessment", "draft", "verification")


def result_model(stage):
    # Lazy imports keep the existing text client usable without import cycles.
    from .query_plan import QueryPlan
    from .evidence_assessment import Assessment
    from .answer_draft import AnswerDraft
    from .answer_verification import Verification
    models = dict(zip(STAGES, (QueryPlan, Assessment, AnswerDraft, Verification)))
    if stage not in models:
        raise ValueError("unsupported RAG machine stage")
    return models[stage]


def schema_entry(stage):
    schema = result_model(stage).model_json_schema()
    canonical = json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {"sha256": hashlib.sha256(canonical.encode()).hexdigest(), "schema": schema}


def schema_manifest():
    return {"machine_protocol": MACHINE_PROTOCOL, "stages": {stage: schema_entry(stage) for stage in STAGES}}
