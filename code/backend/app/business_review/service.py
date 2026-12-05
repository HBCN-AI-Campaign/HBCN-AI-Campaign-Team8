from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path

from sqlalchemy.orm import Session, selectinload

from .. import models
from ..rule_engine.base import RuleResult
from ..rule_engine.runner import run_all


REVIEW_REQUIRED_RULES = {
    "SUPPORTING__CONTRACT_NO",
    "SUPPORTING__BILL_OF_LADING_NO",
    "SUPPORTING__SELLER",
    "SUPPORTING__BUYER",
    "SUPPORTING__AMOUNT",
    "SUPPORTING__QUANTITY",
    "SUPPORTING__UNIT_PRICE",
}

BUYER_CONFLICT_EVIDENCE = [
    {
        "rule_id": "BUYER_BORROWER_RULE_CONFLICT",
        "rule_name": "V2 买方行正文",
        "source": "贷款文件比对要求- V2 20261013.xlsx / Sheet1 / 买方规则行正文",
        "status": "source_conflict",
        "why": "贷款文件比对要求 V2：同一套商业合同、商业订单、运单和形式发票的所有销售方名称都要相符，且与借款人相符。",
        "suggestion": "该段位于买方规则行，但正文使用销售方。",
    },
    {
        "rule_id": "BUYER_BORROWER_RULE_CONFLICT_FIELD_MAP",
        "rule_name": "字段梳理表收货方/买方/服务接收方",
        "source": "贷款文件比对要求-字段梳理（诸葛）.xlsx / 支持性文件交叉校验",
        "status": "source_conflict",
        "why": "字段梳理表：同一套商业合同、商业订单、运单和形式发票的所有收货方名称都要相符，且与借款人相符。",
        "suggestion": "该表将买方/收货方与借款人关联。",
    },
]


def _json_safe(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _canonical_decimal(value) -> str:
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (ArithmeticError, TypeError, ValueError):
        return str(value)


def _has_complete_source_location(source) -> bool:
    if not isinstance(source, dict):
        return False
    page = source.get("page")
    if isinstance(page, bool):
        return False
    try:
        page_number = int(page)
    except (OverflowError, TypeError, ValueError):
        return False
    if page_number < 1:
        return False
    bbox = source.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False
    try:
        x0, y0, x1, y1 = (float(value) for value in bbox)
    except (OverflowError, TypeError, ValueError):
        return False
    return all(math.isfinite(value) for value in (x0, y0, x1, y1)) and x1 > x0 and y1 > y0


def _has_page_quote_without_bbox(source, decision, doc_code) -> bool:
    """A saved page and quote remain usable evidence when precise geometry is absent."""
    page = source.get('page') if isinstance(source, dict) else None
    if type(page) is not int or page < 1:
        return False
    if source.get('doc_code') not in (None, doc_code):
        return False
    if _has_complete_source_location(source):
        return False
    quote = source.get('quote') or source.get('text')
    if isinstance(quote, str) and quote.strip():
        return True
    return any(isinstance(ref, dict) and ref.get('citation_status') == 'verified'
        and ref.get('doc_code', doc_code) == doc_code and ref.get('page') == page
        and isinstance(ref.get('text') or ref.get('quote'), str)
        and (ref.get('text') or ref.get('quote')).strip()
        for ref in (decision.get('evidence_refs') or []))


def _pdf_content_fingerprint(pdf_file: str | None) -> str | None:
    if not pdf_file:
        return None

    from ..config import UPLOAD_DIR

    relative = Path(pdf_file)
    if relative.is_absolute():
        return "invalid-path"

    upload_root = Path(UPLOAD_DIR).resolve()
    parts = relative.parts
    if parts and parts[0].lower() == "uploads":
        root = upload_root
        candidate = root.joinpath(*parts[1:]).resolve()
    else:
        return "invalid-path"

    try:
        candidate.relative_to(root)
    except ValueError:
        return "invalid-path"
    if not candidate.is_file():
        return "missing"

    digest = hashlib.sha256()
    with candidate.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


CASE_CUSTOMER_KEYS = ('case_customer_no', 'customer_name_zh', 'customer_name_en')


def case_customer_identity(task) -> dict:
    """Operator-entered case facts, independent of names extracted from originals."""
    return {key: getattr(task, key) for key in CASE_CUSTOMER_KEYS if getattr(task, key, None)}


def saved_association_inputs(task):
    """Actual working groups only; workflow status and audit do not change facts."""
    receipt = (getattr(task, 'association_data', None) or {}).get('receipt')
    if not isinstance(receipt, dict):
        return None
    return {key: receipt.get(key) for key in ('groups', 'unassigned_document_ids')}


def input_fingerprint(task: models.ReviewTask) -> str:
    from .verifications import effective_statuses
    from ..rule_engine.runner import preload_verifications
    preload_verifications(task)
    documents = []
    for doc in sorted(task.documents, key=lambda item: (str(item.type_code), item.doc_code)):
        documents.append({
            "doc_code": doc.doc_code,
            "type_code": _json_safe(doc.type_code),
            "fields": _json_safe({k: v for k, v in (doc.fields or {}).items()
                                  if k not in {'_field_edits', '_field_verification_bindings'}}),
            "edited_keys": sorted({e['field_key'] for e in (doc.fields or {}).get('_field_edits') or []
                                    if e.get('field_key')}),
            "verification_statuses": effective_statuses(doc),
            "field_sources": _json_safe(doc.field_sources or {}),
            "pdf_file": doc.pdf_file,
            "pdf_content_sha256": _pdf_content_fingerprint(doc.pdf_file),
        })
    payload = {
        "task_code": task.task_code,
        "borrower": task.borrower,
        "drawdown_currency": task.drawdown_currency,
        "drawdown_amount": _canonical_decimal(task.drawdown_amount),
        "documents": documents,
    }
    from .review_configuration import read_config, is_guarantee
    config=read_config(task)
    if config['rule_set_id'] != 'disbursement' or config['privacy_enabled']:
        payload['review_configuration']={k:v for k,v in config.items() if k != 'assistant_fill_enabled'}
    if is_guarantee(task):
        from .subject_groups import subject_fingerprint_inputs
        payload['subjects']=subject_fingerprint_inputs(task)
    if identity := case_customer_identity(task):
        payload['case_customer_identity'] = identity
    if associations := saved_association_inputs(task):
        payload['associations'] = associations
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _finding(result: RuleResult) -> dict:
    from .c1_workflow import node_type
    raw_status = result.status.value
    if raw_status == "fail":
        state, requires_resolution = "fail", True
    elif raw_status == "warn":
        state, requires_resolution = "needs_review", True
    elif raw_status == "skip" and result.rule_id in REVIEW_REQUIRED_RULES:
        state, requires_resolution = "needs_review", True
    elif raw_status == "skip":
        state, requires_resolution = "not_applicable", False
    else:
        state, requires_resolution = "pass", False

    finding = {
        "finding_id": getattr(result, 'finding_id', result.rule_id),
        "tier": "strong_rule",
        "rule_id": result.rule_id,
        "rule_name": result.rule_name,
        "rule_no": result.rule_no,
        "sub_no": result.sub_no,
        "dimension": result.dimension,
        "status": state,
        "raw_status": raw_status,
        "node_type": node_type(result.rule_id),
        "automation_blocked": result.automation_blocked,
        "completion_cause": result.completion_cause,
        "requires_resolution": requires_resolution,
        "why": result.why,
        "suggestion": result.suggestion,
        "evidence": _json_safe(result.detail or []),
        "resolution": None,
        "dependency_document_types": getattr(result, 'dependency_document_types', []),
    }
    if result.rule_id == "SUPPORTING__BUYER":
        finding["business_conflict"] = "BUYER_BORROWER_RULE_CONFLICT"
    if result.rule_id == 'PARSING_READY' and getattr(result, 'field_verification_only', False):
        finding['field_verification_only'] = True
        finding['requires_resolution'] = False
    if finding["node_type"] == "semantic" and raw_status == "warn" and not result.automation_blocked:
        finding["tier"] = "semantic_rule"
    if getattr(result, 'document_ids', None) is not None:
        finding['document_ids'] = list(result.document_ids)
    for key in ('subject_id','subject_label','subject_scope'):
        if hasattr(result,key):finding[key]=deepcopy(getattr(result,key))
    return finding


def _parse_quality_findings(task: models.ReviewTask) -> list[dict]:
    from .verifications import effective_statuses, field_decisions
    from ..parsing.current import current_parsing
    findings = []
    for doc in task.documents:
        sources = doc.field_sources or {}
        verified = effective_statuses(doc)
        decisions = field_decisions(doc)
        audits = current_parsing(doc.fields or {}).get('fields') or {}
        for field_key, value in (doc.fields or {}).items():
            # `_parsing` 等下划线开头的是解析元数据容器（run_id/source_sha256/schema_version…），
            # 不是抽取字段，构造上不可能有页码/坐标证据。若当成字段进来，每份单据都会
            # 凭空多出一条 OCR_QUALITY__<doc>___parsing，要求人工处置并污染"待人工"计数。
            if field_key.startswith("_"):
                continue
            if value is None or value == "":
                continue
            source = sources.get(field_key)
            if not isinstance(source, dict):
                source = {}
            method = source.get("method")
            try:
                confidence = float(source["confidence"])
            except (KeyError, TypeError, ValueError):
                confidence = None
            if confidence is not None and not math.isfinite(confidence):
                confidence = None
            is_vision_candidate = method == "vision_ocr"
            is_missing_location = not _has_complete_source_location(source)
            if verified.get(field_key) == "confirmed" and not is_missing_location:
                is_vision_candidate = False
            decision = decisions.get(field_key) or {}
            bbox_only = is_missing_location and _has_page_quote_without_bbox(source, decision, doc.doc_code)
            machine = (audits.get(field_key) or {}).get('machine') or {}
            # An explicit current verification state survives a valid location.
            # Do not turn field_decisions' default status for legacy plain values
            # into a new warning, or revive a superseded machine doubt after a
            # bound human confirmation. Adoption is independent of verification.
            is_field_pending = bool(machine.get('verification_status')) and (
                decision.get('verification_status') not in {
                    'verified', 'confirmed', 'absent_in_source', 'masked_in_source'}
                and decision.get('working_value') not in (None, '', [], {}))
            if not is_missing_location and not is_vision_candidate and not is_field_pending:
                continue
            finding_id = f"OCR_QUALITY__{doc.doc_code}__{field_key}"[:96]
            reasons = []
            if is_missing_location:
                reasons.append("原文已有页码与引文，但缺少精确坐标框" if bbox_only else "缺少可核验的页码或有效坐标框")
            elif is_vision_candidate:
                reasons.append("来自多模态 OCR 候选识别，需要人工核验")
            if is_field_pending:
                reasons.append("已有工作值，当前核实状态仍为" + str(decision['verification_status']))
                if decision.get('reason'):
                    reasons.append(str(decision['reason']))
            why = f"{doc.doc_code} 的“{field_key}”" + "；".join(reasons) + "。"
            reminder = decision.get('reminder') if is_field_pending else []
            reminder = [reminder] if isinstance(reminder, str) else list(reminder or [])
            if is_field_pending:
                reminder.append("对照原件及跨页同字段写法核实差异；保留工作值，核实前不标为已核实。")
            field_only = ((is_field_pending and not is_missing_location and not is_vision_candidate)
                          or (bbox_only and not is_field_pending and not is_vision_candidate))
            findings.append({
                "finding_id": finding_id,
                "tier": "parse_quality",
                "rule_id": "OCR_PARSE_QUALITY_REVIEW",
                "rule_name": "解析质量复核",
                "dimension": "E",
                "status": "needs_review",
                "raw_status": "warn",
                # A semantic field reminder must not create a new non-waivable
                # approval boundary. Existing location/vision handling is kept.
                "requires_resolution": not field_only,
                "field_verification_only": field_only,
                "why": why,
                "reason": why,
                "reminder": reminder,
                "related_fields": ([{"doc_id": doc.id, "field_key": field_key}]
                                   if type(getattr(doc, 'id', None)) is int else []),
                "field_verification": ({name: deepcopy(decision.get(name)) for name in (
                    'working_value', 'verification_status', 'value_origin', 'reason',
                    'reminder', 'issues', 'scope', 'evidence_refs')} if is_field_pending else None),
                "evidence_refs": deepcopy(decision.get('evidence_refs') or []) if is_field_pending else [],
                "suggestion": ("；".join(reminder) if is_field_pending else
                               "可按已保存页码与引文查看原文；当前没有精确坐标框。" if bbox_only else
                               "请对照原始 PDF 核实字段；完成核实前不得作为自动通过依据。"),
                "evidence": [
                    ["单据", doc.doc_code, ""],
                    ["字段", field_key, ""],
                    ["页码", str(source.get("page") or "待定位"), ""],
                    ["识别准确度", f"{confidence:.0%}" if confidence is not None else "未提供", ""],
                ],
                "resolution": None,
            })
    return findings


def eager_load_verifications(db: Session, task: models.ReviewTask) -> None:
    """把单据的人工核实层随对象预加载好，使 `run_all` 内的属性访问不触发查询。

    契约（架构师 2026-10-25）：**规则层只读已随对象加载好的属性，不触发 DB 查询**。
    `Document.field_verifications` 默认惰性加载——规则层一旦访问就会把一次查询
    偷偷推进规则层，违背上述契约；因此由**调用方**（本层与路由的 run_all 入口）
    负责预加载。同 session 身份映射共享，加载的是 `task.documents` 上同一批实例。
    """
    db.query(models.ReviewTask).options(
        selectinload(models.ReviewTask.documents).selectinload(models.Document.field_verifications)
    ).filter_by(id=task.id).one()


def _candidate_comparisons(task, findings):
    """Add grounded candidate references without accepting them as field values."""
    from types import SimpleNamespace
    from .verifications import field_decisions
    comparison_docs = []
    used = 0
    for doc in task.documents:
        values = dict(doc.fields or {})
        values.pop('_parsing', None)
        values.pop('_parsing_current', None)
        sources = dict(doc.field_sources or {})
        for key, decision in field_decisions(doc).items():
            values[key] = decision['suggested_value'] if decision['analysis_eligible'] else None
            sources[key] = decision['source']
            if decision['analysis_eligible'] and decision['effective_value'] is None:
                used += 1
        # Candidate values need a candidate projection. Reusing the persisted
        # missing/conflicting projection would mask them again inside run_all.
        values.pop('_rule_fields', None)
        comparison_docs.append(SimpleNamespace(type_code=doc.type_code, fields=values, field_sources=sources, doc_code=doc.doc_code, pdf_file=doc.pdf_file))
    if not used:
        return
    by_id = {finding['rule_id']: finding for finding in findings}
    for result in run_all(comparison_docs):
        if result.status.value == 'skip' or not result.detail:
            continue
        finding = by_id.get(result.rule_id)
        if finding is None or finding['status'] == 'pass':
            continue
        finding['candidate_reference'] = dict(status='unverified',
            value={'pass': True, 'fail': False}.get(result.status.value), value_origin='code',
            comparison_status=result.status.value, why=result.why, evidence=_json_safe(result.detail or []),
            notice='代码按当前可用值/候选计算的初审参考；核实状态不变，不是正式审核或放行结论。')


def persist_working_values(task, actor_id=None):
    """Persist parser/SDK selections in the authorized task transaction."""
    from .verifications import field_decisions, effective_statuses
    for doc in task.documents:
        decisions = field_decisions(doc)
        manual_statuses = effective_statuses(doc)
        fields, sources = dict(doc.fields or {}), dict(doc.field_sources or {})
        adoption = dict(fields.get('_auto_adoptions') or {})
        for key, decision in decisions.items():
            if decision.get('value_origin') == 'human' or key in manual_statuses:
                continue
            if decision['working_value'] == fields.get(key) and not decision.get('auto_adopted'):
                continue
            fields[key] = decision['working_value']
            sources[key] = decision['source']
            adoption[key] = {name: decision[name] for name in (
                'working_value', 'confidence', 'confidence_source', 'adoption_basis',
                'verification_issues', 'source', 'value_origin', 'verification_status', 'reason', 'reminder', 'evidence_refs')}
            previous = (fields.get('_auto_adoptions') or {}).get(key) or {}
            if all(previous.get(name) == value for name, value in adoption[key].items()):
                adoption[key] = previous
            else:
                adoption[key].update(actor_id=actor_id, adopted_by='system',
                    adopted_at=datetime.now(timezone.utc).isoformat())
        if adoption:
            fields['_auto_adoptions'] = adoption
            doc.fields, doc.field_sources = fields, sources


def evaluate_review(task, results, *, run_models=True, previous_run=None, rule_snapshot=None,
                    change_scope=None):
    """Compute on a loaded snapshot; no database work or transaction required."""
    from .c1 import VERSION
    from .c1_workflow import run_c1
    findings = [_finding(item) for item in results]
    from .transaction_groups import resolve_groups, scope_findings
    from .review_configuration import is_guarantee
    if is_guarantee(task):
        from .subject_groups import subject_view
        transaction_groups = {'mode':'guarantee_subjects', **(
            deepcopy(rule_snapshot['subjects']) if rule_snapshot and 'subjects' in rule_snapshot else subject_view(task))}
    else:
        transaction_groups = resolve_groups(task, run_models=run_models, previous_run=previous_run)
        findings = scope_findings(task, findings, transaction_groups, rule_snapshot=rule_snapshot)
    findings.extend(_parse_quality_findings(task))
    from .rule_settings import bind_rule_settings, snapshot_receipt
    bind_rule_settings(task, findings, rule_snapshot)
    from .incremental import basis, batch_rule_dependencies, code_version
    version = code_version()
    document_cache = {}
    batch_dependencies = batch_rule_dependencies(findings, rule_snapshot)
    for finding in findings:
        finding['reuse_basis'] = basis(task, finding, version, document_cache,
            rule_snapshot=rule_snapshot, batch_dependencies=batch_dependencies.get(finding['finding_id']))
    old = {f['finding_id']: f for f in (previous_run.findings or [])} if previous_run else {}
    previous_findings = [f for f in old.values() if any(
        n['finding_id'] == f['finding_id'] and n['reuse_basis'] == f.get('reuse_basis')
        for n in findings)] if (previous_run and
        (previous_run.decision_model or {}).get('version') == VERSION) else []
    options = {'previous_findings': [] if (change_scope or {}).get('force_review') else previous_findings, 'rule_snapshot': rule_snapshot}
    if run_models and previous_run and (change_scope or {}).get('kind') == 'rules':
        from .scoped_review import evaluate_selected
        decision = evaluate_selected(task, findings, previous_run, change_scope, rule_snapshot,
                                     _has_complete_source_location)
    else:
        decision = (run_c1(task, findings, _has_complete_source_location, review_all=True, **options) if run_models else
                {"status": "pending", "runs": [], "calls": [], "skipped": [],
                 "reason": "当前字段已刷新；待通过现有重新审核入口执行本轮C1，未沿用旧AI结论。"})
    reused = set(decision.get('reused_rule_ids') or [])
    if reused:
        decision['reused_run_id'] = previous_run.id
        for finding in findings:
            if finding['finding_id'] in reused:
                finding['reused_from_run_id'] = previous_run.id
                finding['reused_from_input_hash'] = previous_run.input_hash
                finding['reused_from_task_version'] = (old[finding['finding_id']].get('initial_review_basis') or {}).get('task_version')
                if (change_scope or {}).get('kind') == 'rules':
                    continue  # Already retained the complete saved row, including its basis and audit.
                finding['risk_level'] = old[finding['finding_id']].get('risk_level')
                finding['risk_reason'] = old[finding['finding_id']].get('risk_reason')
                finding['related_fields'] = deepcopy(old[finding['finding_id']].get('related_fields') or [])
                if old[finding['finding_id']].get('resolution'):
                    finding['resolution'] = deepcopy(old[finding['finding_id']]['resolution'])
    # Diagnostics have no paid C1 row, but unchanged dispositions still survive.
    for finding in findings:
        prior = old.get(finding['finding_id'])
        if not prior:
            continue
        if prior.get('previous_resolution'):
            finding['previous_resolution'] = deepcopy(prior['previous_resolution'])
            finding['previous_resolution_run_id'] = prior.get('previous_resolution_run_id')
            if prior.get('resolution_review_required') and not finding.get('resolution'):
                finding['resolution_review_required'] = True
                finding['requires_resolution'] = True
        if (finding['tier'] == 'parse_quality' and
                finding['reuse_basis'] == prior.get('reuse_basis')):
            finding['resolution'] = deepcopy(prior.get('resolution'))
            finding['reused_from_run_id'] = previous_run.id
        elif prior.get('resolution') and not finding.get('resolution'):
            finding['previous_resolution'] = deepcopy(prior['resolution'])
            finding['previous_resolution_run_id'] = previous_run.id
            finding['resolution_review_required'] = True
            finding['requires_resolution'] = True
    decision['reuse_scope'] = {f['finding_id']: f['reuse_basis'] for f in findings}
    decision['rule_settings_snapshot'] = snapshot_receipt(rule_snapshot)
    decision['transaction_groups'] = transaction_groups
    if getattr(task, 'review_knowledge', None) is not None:
        decision['review_knowledge'] = deepcopy(task.review_knowledge)
    return findings, decision


def create_review_run(
    db: Session,
    task: models.ReviewTask,
    *,
    results: list[RuleResult] | None = None,
    actor_id: int | None = None,
    run_models: bool = True,
    evaluation: tuple | None = None,
    rule_snapshot: dict | None = None,
) -> models.BusinessReviewRun:
    if evaluation is None and run_models:
        from ..assistant_review_knowledge import freeze_review_knowledge
        task.review_knowledge = freeze_review_knowledge(db, actor_id)
    elif evaluation is None:
        task.review_knowledge = None
    if results is None:
        eager_load_verifications(db, task)   # 规则层不得触发查询：先加载好再进 run_all
        if rule_snapshot is None:
            from .review_configuration import snapshot_for_task
            rule_snapshot = snapshot_for_task(db, task)
    persist_working_values(task, actor_id)
    findings, decision = evaluation if evaluation is not None else evaluate_review(
        task, results if results is not None else run_all(task.documents, rule_snapshot=rule_snapshot),
        run_models=run_models, rule_snapshot=rule_snapshot)
    row = models.BusinessReviewRun(
        task_id=task.id,
        input_hash=input_fingerprint(task),
        status="needs_review",
        findings=findings,
        decision_model=decision,
        advisories={},
        created_by=actor_id,
    )
    refresh_run_status(row)
    db.add(row)
    db.flush()
    return row


def latest_review_run(db: Session, task_id: int) -> models.BusinessReviewRun | None:
    return (
        db.query(models.BusinessReviewRun)
        .filter_by(task_id=task_id)
        .order_by(models.BusinessReviewRun.id.desc())
        .first()
    )


def is_current(run: models.BusinessReviewRun, task: models.ReviewTask) -> bool:
    return run.input_hash == input_fingerprint(task)


def lock_task_inputs(db: Session, task: models.ReviewTask) -> models.ReviewTask:
    locked_task = (
        db.query(models.ReviewTask)
        .populate_existing()
        .with_for_update()
        .filter_by(id=task.id)
        .first()
    )
    if locked_task is None:
        raise LookupError("审核任务不存在")
    (
        db.query(models.Document)
        .populate_existing()
        .with_for_update()
        .filter_by(task_id=task.id)
        .order_by(models.Document.id)
        .all()
    )
    db.expire(locked_task, ["documents"])
    return locked_task


def _lock_current_run(db: Session, task: models.ReviewTask, run: models.BusinessReviewRun) -> models.BusinessReviewRun:
    task = lock_task_inputs(db, task)
    locked = (
        db.query(models.BusinessReviewRun)
        .populate_existing()
        .with_for_update()
        .filter_by(id=run.id, task_id=task.id)
        .first()
    )
    if locked is None:
        raise LookupError("审核记录不存在")

    db.expire(task, ["status", "borrower", "drawdown_currency", "drawdown_amount", "documents"])
    if task.status == models.TaskStatus.COMPLETED:
        raise ValueError("已归档任务的审核记录不可变更")
    latest = latest_review_run(db, task.id)
    if latest is None or latest.id != locked.id:
        raise ValueError("审核版本已更新，请刷新后重试")
    if not is_current(locked, task):
        raise ValueError("材料已变化，当前审核结论失效；请重新运行审核")
    return locked


def _current_source_projected_findings(db, task, run):
    from .parse_quality_projection import project_findings
    current_diagnostic_ids = {item.get('finding_id') for item in _parse_quality_findings(task)}
    events = (db.query(models.BusinessReviewEvent)
        .filter_by(task_id=task.id, run_id=run.id, action='resolve_fields_ai')
        .order_by(models.BusinessReviewEvent.id.asc()).all())
    return project_findings(run.findings or [], task.documents, events, run_id=run.id,
                            current_diagnostic_ids=current_diagnostic_ids)


def unresolved_findings(run: models.BusinessReviewRun, *, db=None, task=None) -> list[dict]:
    from .completion_gate import blocking_reason
    from .rule_settings import applied_disabled
    findings = (_current_source_projected_findings(db, task, run)
                if db is not None and task is not None else run.findings or [])
    return [
        item for item in findings
        if not applied_disabled(item) and
        (blocking_reason(item) or (item.get("requires_resolution") and not item.get("resolution")))
    ]


def refresh_run_status(run: models.BusinessReviewRun) -> None:
    run.status = "needs_review" if unresolved_findings(run) or initial_review_incomplete(run) else "ready_for_approval"


def _execution_error(run) -> bool:
    model = run.decision_model or {}
    return bool(model.get('retryable') or
                ((model.get('field_resolution') or {}).get('errors')) or
                any((finding.get('c1_review') or {}).get('service_error') for finding in (run.findings or [])))


def initial_review_incomplete(run) -> bool:
    return ((run.decision_model or {}).get('status') in {'pending', 'not_run', 'not_configured'}
            or _execution_error(run))


def run_response(
    run: models.BusinessReviewRun | None, task: models.ReviewTask, *,
    current_input_digest: str | None = None,
    db=None,
) -> dict:
    from .completion_gate import blocking_reason, resolution_blocking_reason
    from .read_projection import display_reference_provenance
    from .rule_settings import review_version_binding
    if current_input_digest is None:
        current_input_digest = input_fingerprint(task)
    if run is None:
        return {
            "status": "not_run",
            "is_current": False,
            "retryable": False,
            "current_input_digest": current_input_digest,
            "review_version": review_version_binding(None, task.task_code),
            "findings": [],
            "decision_model": {"status": "not_configured", "threshold": 0.9},
            "advisories": {},
        }
    findings = (_current_source_projected_findings(db, task, run)
                if db is not None else deepcopy(run.findings or []))
    source_check_applied = any(item.get('current_technical_condition') == 'current_source_check_satisfied'
                               for item in findings)
    return {
        "run_id": run.id,
        "task_code": task.task_code,
        "status": "needs_review" if (unresolved_findings(run, db=db, task=task)
                                      or initial_review_incomplete(run)
                                      or (source_check_applied and run.input_hash != current_input_digest))
                  else "ready_for_approval",
        "is_current": run.input_hash == current_input_digest,
        "retryable": (run.input_hash == current_input_digest and task.status != models.TaskStatus.COMPLETED
                      and _execution_error(run)),
        "current_input_digest": current_input_digest,
        "input_hash": run.input_hash,
        "review_version": review_version_binding(run, task.task_code),
        "created_at": run.created_at,
        "findings": [
            {**(deepcopy(item) if getattr(run, 'reference_sources_projected', False)
                else display_reference_provenance(item)),
             'rule_version_status': 'recorded' if item.get('rule_revision') else 'not_recorded',
             "completion_blocked_reason": blocking_reason(item),
             "resolution_blocked_reason": resolution_blocking_reason(item)}
            for item in findings],
        "decision_model": run.decision_model or {"status": "not_configured", "threshold": 0.9},
        "advisories": run.advisories or {},
    }


def record_resolution(
    db: Session,
    task: models.ReviewTask,
    run: models.BusinessReviewRun,
    *,
    finding_id: str,
    action: str,
    reason: str,
    actor: models.User,
) -> dict:
    # 理由可空但必须留痕（用户 2026-10-25 裁决）：不强制填写，但一律记录谁、何时、
    # 依据哪次审核版本处置了哪一条；未填理由会被标出，便于事后筛出来复核。
    reason_text = (reason or "").strip()
    run = _lock_current_run(db, task, run)
    findings = deepcopy(run.findings or [])
    finding = next((item for item in findings if item.get("finding_id") == finding_id), None)
    if finding is None:
        raise LookupError("审核项不存在")
    from .completion_gate import blocking_reason
    if not finding.get("requires_resolution") and not finding.get("hard_rule_difference"):
        raise ValueError("该审核项无需处置")
    previous_resolution = deepcopy(finding.get("resolution"))
    if finding.get("status") == "fail" and action != "approve_exception":
        raise ValueError("明确不一致项只能更正/补件，或由审核人记录人工例外")
    if finding.get("status") != "fail" and action == "approve_exception":
        raise ValueError("只有明确不一致项可以登记人工例外")

    now = datetime.now(timezone.utc).isoformat()
    finding["resolution"] = {
        "action": action,
        "reason": reason_text,
        "actor_id": actor.id,
        "actor_name": actor.display_name,
        "recorded_at": now,
        "reason_provided": bool(reason_text),
        "run_id": run.id,
        "input_hash": run.input_hash,
    }
    finding['resolution_review_required'] = False
    # Check the proposed disposition before persisting it. The missing
    # disposition must not reject itself; independent hard blockers remain.
    blocked = blocking_reason(finding)
    if blocked:
        raise ValueError(blocked + "；不能通过登记处置解除该阻断")
    run.findings = findings
    refresh_run_status(run)
    db.add(models.BusinessReviewEvent(
        run_id=run.id,
        task_id=task.id,
        finding_id=finding_id,
        actor_id=actor.id,
        action=action,
        reason=reason_text,
        detail={"reason_provided": bool(reason_text), "input_hash": run.input_hash,
                "operation": "correct_resolution" if previous_resolution else "record_resolution",
                "previous_resolution": previous_resolution,
                "resolution": deepcopy(finding['resolution'])},
    ))
    return finding


def record_advisory(
    db: Session,
    task: models.ReviewTask,
    run: models.BusinessReviewRun,
    *,
    finding_id: str,
    status: str,
    answer: str | None,
    citations: list[dict],
    actor: models.User,
    full_answer: str | None = None,
    answer_source: str | None = "ai",
) -> None:
    run = _lock_current_run(db, task, run)
    if not any(item.get("finding_id") == finding_id for item in (run.findings or [])):
        raise LookupError("审核项不存在")
    advisories = dict(run.advisories or {})
    advisories[finding_id] = {
        "status": status,
        "answer": answer,
        "full_answer": full_answer,
        "answer_source": answer_source,
        "citations": _json_safe(citations),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "created_by": actor.id,
    }
    run.advisories = advisories
    db.add(models.BusinessReviewEvent(
        run_id=run.id,
        task_id=task.id,
        finding_id=finding_id,
        actor_id=actor.id,
        action="llm_reference",
        reason=status,
        detail={"citations": _json_safe(citations)},
    ))


def archive_review_task(
    db: Session,
    task: models.ReviewTask,
    run: models.BusinessReviewRun,
    *,
    actor: models.User,
    comment: str,
) -> None:
    from types import SimpleNamespace
    run = _lock_current_run(db, task, run)
    from ..workbench_mail_service import guarantee_checker_allowed
    if not guarantee_checker_allowed(task, actor):
        raise ValueError('仅指定复核人可在待复核时归档担保任务')
    if task.status != models.TaskStatus.TO_RECHECK:
        raise ValueError("任务尚未进入审核人复核环节")
    from .rule_settings import current_configuration_findings
    findings = current_configuration_findings(db, run.findings)
    if any((item.get('current_rule_configuration') or {}).get('pending_review') for item in findings):
        raise ValueError('规则配置已变更，请先在审核页重审受影响项，再关闭归档')
    if initial_review_incomplete(run):
        raise ValueError('本版本AI初审尚未完整执行或存在技术失败，不能归档；请重试后再复核')
    unresolved = unresolved_findings(SimpleNamespace(id=run.id, findings=findings), db=db, task=task)
    if unresolved:
        ids = "、".join(item["finding_id"] for item in unresolved[:8])
        raise ValueError(f"仍有未处置的审核项，不能归档：{ids}")

    from ..workbench_mail_service import assert_mail_reviewed
    mail_review = assert_mail_reviewed(db, task, run)
    task.status = models.TaskStatus.COMPLETED
    db.add(models.BusinessReviewEvent(
        run_id=run.id,
        task_id=task.id,
        actor_id=actor.id,
        action="complete",
        reason=comment.strip(),
        detail={"input_hash": run.input_hash, "mail_version_id": mail_review.version_id,
                "mail_review_id": mail_review.id},
    ))
