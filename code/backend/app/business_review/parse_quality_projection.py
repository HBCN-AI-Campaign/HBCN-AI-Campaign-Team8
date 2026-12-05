"""Narrow, read-only projection for explicitly rechecked parse-source diagnostics."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json


DIAGNOSTIC_RULE_ID = 'OCR_PARSE_QUALITY_REVIEW'
PROOF_KEY = 'current_source_checks'


def value_digest(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


def _valid_source(source) -> bool:
    from .service import _has_complete_source_location
    return _has_complete_source_location(source)


def current_check(document, field_key: str) -> dict | None:
    """Describe the current source fact without asserting historical equality."""
    from .verifications import effective_statuses, field_decisions

    fields = document.fields or {}
    source = (document.field_sources or {}).get(field_key)
    decision = field_decisions(document).get(field_key) or {}
    verification = effective_statuses(document).get(field_key) or decision.get('verification_status')
    receipt = fields.get('_parsing') or {}
    source_sha256 = receipt.get('source_sha256')
    if (not source_sha256 or not _valid_source(source)
            or source.get('doc_code') not in (None, document.doc_code)
            or source.get('source_sha256') not in (None, source_sha256)
            or verification not in {'verified', 'confirmed'}):
        return None
    return {
        'field_key': field_key,
        'value_sha256': value_digest(fields.get(field_key)),
        'source_sha256': source_sha256,
        'source_digest': value_digest(source),
        'verification_status': verification,
        'page': source.get('page'),
        'bbox': list(source.get('bbox') or []),
    }


def build_source_checks(previous_run, current_documents, *, cached_only: bool,
                        current_diagnostic_ids=None, document_ids=None, field_keys=None) -> list[dict]:
    """Capture only current checks for exact old missing-source diagnostics.

    The event intentionally makes no claim that an old value/source was equal
    before refresh; it records the checked current value and source only.
    """
    if not cached_only or previous_run is None or current_diagnostic_ids is None:
        return []
    current = {getattr(doc, 'id', None): doc for doc in current_documents}
    current_diagnostic_ids = set(current_diagnostic_ids)
    allowed_documents = set(document_ids or current)
    allowed_fields = set(field_keys or ())
    checks = []
    for finding in previous_run.findings or []:
        if (finding.get('rule_id') != DIAGNOSTIC_RULE_ID
                or finding.get('tier') != 'parse_quality'):
            continue
        if finding.get('finding_id') in current_diagnostic_ids:
            continue
        for ref in finding.get('related_fields') or []:
            if (not isinstance(ref, dict) or ref.get('doc_id') not in current
                    or ref.get('doc_id') not in allowed_documents or not ref.get('field_key')
                    or (allowed_fields and ref.get('field_key') not in allowed_fields)):
                continue
            doc_id, field_key = ref['doc_id'], str(ref['field_key'])
            new_doc = current[doc_id]
            if not ((new_doc.fields or {}).get('_parsing') or {}).get('source_sha256'):
                continue
            checked = current_check(new_doc, field_key)
            if checked is None:
                continue
            checks.append({
                'diagnostic_identity': finding.get('finding_id'),
                'rule_id': DIAGNOSTIC_RULE_ID,
                'tier': 'parse_quality',
                'document_id': doc_id,
                'doc_code': new_doc.doc_code,
                'field_key': field_key,
                **checked,
                'condition': 'current_source_check_satisfied',
                'historical_value_equality_claimed': False,
            })
    return checks


def project_findings(findings, documents, events, *, run_id, current_diagnostic_ids=None) -> list[dict]:
    """Apply matching current-source proofs to copies of exact diagnostic rows."""
    from .verifications import effective_statuses

    docs = {getattr(doc, 'id', None): doc for doc in documents or []}
    if current_diagnostic_ids is None:
        return [deepcopy(item) for item in findings or []]
    current_diagnostic_ids = set(current_diagnostic_ids)
    proofs = {}
    for event in events or []:
        if (getattr(event, 'run_id', None) != run_id
                or getattr(event, 'action', None) != 'resolve_fields_ai'):
            continue
        detail = getattr(event, 'detail', None) or {}
        if detail.get('cached_only') is not True:
            continue
        for proof in detail.get(PROOF_KEY) or []:
            if (isinstance(proof, dict) and proof.get('condition') == 'current_source_check_satisfied'
                    and proof.get('historical_value_equality_claimed') is False
                    and proof.get('rule_id') == DIAGNOSTIC_RULE_ID
                    and proof.get('tier') == 'parse_quality'):
                proofs[(proof.get('diagnostic_identity'), proof.get('document_id'), proof.get('field_key'))] = proof

    projected = []
    for original in findings or []:
        item = deepcopy(original)
        if item.get('rule_id') != DIAGNOSTIC_RULE_ID or item.get('tier') != 'parse_quality':
            projected.append(item)
            continue
        if item.get('finding_id') in current_diagnostic_ids:
            projected.append(item)
            continue
        matched = None
        for ref in item.get('related_fields') or []:
            if not isinstance(ref, dict):
                continue
            doc = docs.get(ref.get('doc_id'))
            field_key = ref.get('field_key')
            proof = proofs.get((item.get('finding_id'), ref.get('doc_id'), field_key))
            if doc is None or proof is None:
                continue
            current = current_check(doc, str(field_key))
            receipt = (doc.fields or {}).get('_parsing') or {}
            if (current is None
                    or current['value_sha256'] != proof.get('value_sha256')
                    or current['source_sha256'] != proof.get('source_sha256')
                    or current['source_digest'] != proof.get('source_digest')
                    or current['verification_status'] != proof.get('verification_status')
                    or receipt.get('source_sha256') != proof.get('source_sha256')):
                continue
            matched = proof
            break
        if matched is not None:
            # This marker exists only on the detached read/completion projection.
            # It suppresses the one stale location blocker, not run freshness.
            item['current_technical_condition'] = 'current_source_check_satisfied'
            item['current_source_check'] = deepcopy(matched)
            item['requires_resolution'] = False
        projected.append(item)
    return projected
