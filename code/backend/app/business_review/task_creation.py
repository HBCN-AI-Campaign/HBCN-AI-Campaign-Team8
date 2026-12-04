"""Task creation shared by the HTTP adapter and durable submit worker.

No commit: the caller owns task, receipt mapping and review enqueue together.
"""
from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..models import Role, User
from ..schemas import TaskCreate
from . import verifications


def _next_task_code(db: Session) -> str:
    """生成自增任务编号，格式 `YYYY-NNNN`（按自然年内序号递增）。

    以当前年份为前缀，取该年已有任务的最大序号 +1。无合同号依赖，纯库内自增。
    """
    import datetime as _dt

    year = _dt.datetime.now().year
    if db.bind.dialect.name == 'postgresql':
        from sqlalchemy import text
        db.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key': f'hbcn_task_number:{year}'})
    prefix = f"{year}-"
    last = (
        db.query(models.ReviewTask)
        .filter(models.ReviewTask.task_code.like(f"{prefix}%"))
        .order_by(models.ReviewTask.task_code.desc())
        .first()
    )
    seq = 1
    if last and last.task_code.startswith(prefix):
        try:
            seq = int(last.task_code.split("-", 1)[1]) + 1
        except (ValueError, IndexError):
            seq = 1
    return f"{prefix}{seq:04d}"


def _lock_submission(db, run_id):
    if db.bind.dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'),
            {'key': 'hbcn:submission:' + run_id})


def create_upload_task(db: Session, run_id: str, user: User, *, customer_no=None, customer_name_zh=None,
                       customer_name_en=None, association_confirmation_required=True, review_config=None) -> models.ReviewTask:
    """Save a real task identity with accepted originals, before any parsing.

    Empty strings represent unknown text in the existing non-null columns;
    amount/customer remain NULL. No document type or business result is invented.
    The caller commits this mapping with the parse request and native queue job.
    """
    if not user.is_active or user.role != Role.OPERATOR:
        raise HTTPException(403, "仅有效经办人可建单")
    _lock_submission(db, run_id)
    existing = db.get(models.ParsingTaskSubmission, run_id)
    if existing:
        task = existing.task
        if task.submitted_by != user.id:
            raise HTTPException(403, "上传编号不属于当前经办人")
        supplied = (customer_no, customer_name_zh, customer_name_en, bool(association_confirmation_required))
        stored = (task.case_customer_no, task.customer_name_zh, task.customer_name_en,
                  bool(task.association_confirmation_required))
        if supplied != stored:
            raise HTTPException(409, "该上传编号已绑定另一组客户和关联设置；请继续原任务或使用新的上传编号")
    else:
        task = models.ReviewTask(task_code=_next_task_code(db), borrower='',
            drawdown_currency='', drawdown_amount=None, submitted_by=user.id)
        task.case_customer_no = customer_no
        task.customer_name_zh = customer_name_zh
        task.customer_name_en = customer_name_en
        task.borrower = customer_name_en or ''
        task.association_confirmation_required = bool(association_confirmation_required)
        if review_config:
            from .review_configuration import store_config
            store_config(task, review_config)
        db.add(models.ParsingTaskSubmission(run_id=run_id, task=task))
        db.flush()
    return task


def create_task(db: Session, payload: TaskCreate, user: User) -> models.ReviewTask:
    from ..execution.service import assert_current_execution
    assert_current_execution(db)
    if not user.is_active or user.role != Role.OPERATOR:
        raise HTTPException(403, "仅有效经办人可建单")
    task = None
    existing = None
    receipt_cache = {}
    if not payload.documents:
        raise HTTPException(400, '请先添加材料；上传受理中的任务由上传入口建立')
    codes = [document.doc_code for document in payload.documents]
    if any(not code.strip() for code in codes) or len(codes) != len(set(codes)):
        raise HTTPException(400, '单据编号不能为空或重复，请核对材料列表')
    if payload.submission_run_id:
        _lock_submission(db, payload.submission_run_id)
        if not payload.documents or any(d.parse_run_id != payload.submission_run_id for d in payload.documents):
            raise HTTPException(400, "上传编号必须对应本批解析单据")
        from ..parsing.jobs import read_run
        try:
            receipt_cache[(user.id, payload.submission_run_id)] = read_run(
                payload.submission_run_id, user.id, db=db)
        except (FileNotFoundError, ValueError):
            raise HTTPException(400, "解析凭据不存在") from None
        existing = db.get(models.ParsingTaskSubmission, payload.submission_run_id)
        if existing:
            task = existing.task
            if task.submitted_by != user.id:
                raise HTTPException(403, '上传编号不属于当前经办人')
            if task.documents:
                return task  # Already bound atomically with its review acceptance.

    from .review_configuration import GUARANTEE_RULE_SETS
    guarantee_case = payload.rule_set_id in GUARANTEE_RULE_SETS
    has_case_identity = bool((payload.customer_no if guarantee_case else None) or payload.customer_name_zh or payload.customer_name_en)
    if has_case_identity and not guarantee_case and not all((payload.customer_no, payload.customer_name_zh, payload.customer_name_en)):
        raise HTTPException(400, '本次客户号和中英文名称需完整填写')

    # New case-local input never reads from or writes to the shared Customer master.
    customer = None
    if payload.customer_no and not has_case_identity:
        customer = (
            db.query(models.Customer)
            .filter_by(customer_no=payload.customer_no)
            .first()
        )
        if not customer:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="客户号不存在")

    if task is None:
        task = models.ReviewTask(task_code=_next_task_code(db), submitted_by=user.id)
    task.customer_id = customer.id if customer else None
    task.case_customer_no = payload.customer_no if has_case_identity else None
    task.customer_name_zh = payload.customer_name_zh if has_case_identity else None
    task.customer_name_en = payload.customer_name_en if has_case_identity else None
    task.association_confirmation_required = bool(payload.association_confirmation_required)
    from .review_configuration import freeze_config, store_config, is_guarantee
    if not (task.association_data or {}).get('_review_config'):
        if payload.rule_set_id != 'disbursement' or payload.assistant_fill_enabled or payload.privacy_enabled:
            store_config(task, freeze_config(db, payload.rule_set_id, payload.assistant_fill_enabled, payload.privacy_enabled))
    task.borrower = payload.customer_name_en or payload.borrower or ''
    task.drawdown_currency = payload.drawdown_currency
    task.drawdown_amount = payload.drawdown_amount
    seen_originals = set()
    for d in payload.documents:
        from ..parsing.jobs import verified_document
        try:
            fields,sources=verified_document(d,user.id,db=db,receipt_cache=receipt_cache)
        except (ValueError,FileNotFoundError) as exc:
            raise HTTPException(400,str(exc)) from None
        original = (fields.get('_parsing') or {}).get('source_sha256') or d.pdf_file
        if original and original in seen_originals:
            raise HTTPException(400, '同一原件不能重复建入任务，请删除重复材料，避免金额重复累计')
        if original:
            seen_originals.add(original)
        task.documents.append(
            models.Document(
                doc_code=d.doc_code, type_code=d.type_code, fields=fields,
                pdf_file=d.pdf_file, field_sources=sources,
            )
        )
    from ..parsing.facility import attach_facility_context, task_facility_request
    try:
        if not is_guarantee(task):
            attach_facility_context(task.documents,
            payload.facility_selection.model_dump() if payload.facility_selection else None,user.id,
            task_facility_request(task))
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from None
    db.add(task)
    if payload.submission_run_id and existing is None:
        db.add(models.ParsingTaskSubmission(run_id=payload.submission_run_id, task=task))
    db.flush()  # Task/documents and the receipt mapping share the caller transaction.
    # 建单时的人工核实终态（写人工核实层；**不碰 `_parsing`**，回执保持机器证据）
    docs_by_code = {doc.doc_code: doc for doc in task.documents}
    for d in payload.documents:
        doc = docs_by_code.get(d.doc_code)
        if doc is None:
            continue
        for item in d.field_verifications:
            try:
                item_status = verifications.parse_status(item.status)
                verifications.validate(item_status, item.source_ref)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            verifications.record(
                db, task=task, doc_id=doc.id, field_key=item.field_key, status=item_status,
                basis_note=item.basis_note, source_ref=item.source_ref, actor=user,
            )

    # Numeric -> DBAPI -> Numeric may round on SQLite or a misconfigured driver.
    # Verify actual storage, not the identity-map value, before running rules.
    db.refresh(task, attribute_names=["drawdown_amount"])
    if task.drawdown_amount != payload.drawdown_amount:
        raise HTTPException(503, detail={
            "code": "TASK_AMOUNT_STORAGE_PRECISION",
            "message": "当前数据库写入后金额精度发生变化，任务未保存；请配置支持精确金额的数据库及驱动后重试。",
        })

    if settings.BUSINESS_EXECUTION_MODE == 'postgres' and task.association_confirmation_required and not is_guarantee(task):
        from .execution import enqueue_association
        enqueue_association(db, task, user.id)
    elif settings.BUSINESS_EXECUTION_MODE == 'postgres':
        from .execution import enqueue_review
        enqueue_review(db, task, user.id, advance_stage=True)
    else:
        # Keep synchronous evaluation only in the explicit isolated-test adapter.
        from .orchestration import run_and_persist
        run_and_persist(db, task, actor_id=user.id)
        task.needs_recheck = False
        task.status = models.TaskStatus.TO_RECHECK
    return task
