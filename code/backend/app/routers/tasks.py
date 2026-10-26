"""任务路由：创建任务、触发核对、查询结果。体现权限雏形。"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..models import Role, TaskStatus, User
from ..parse_agent import parse_files
from ..review_agent import run_review, build_session
from ..rule_engine import run_all, summarize
from ..rule_orchestrator import run_rules
from ..rule_result_persistence import build_check_result, result_to_out
from ..summary_agent_client import fetch_summary
from ..schemas import (
    AIResolveIn,
    AIResolveOut,
    AISession,
    CheckResultOut,
    DashboardStats,
    DocFieldsUpdateIn,
    ParseResult,
    ReviewSummaryOut,
    RunSummary,
    StatusAction,
    SummaryGenerateIn,
    TaskCreate,
    TaskDetail,
    TaskOut,
)
from ..security import get_current_user, require_role


def _result_out(r) -> CheckResultOut:
    return result_to_out(r, CheckResultOut)


def _task_out(task: "models.ReviewTask") -> TaskOut:
    """统一构建 TaskOut DTO，避免各处重复。"""
    return TaskOut(
        id=task.id, task_code=task.task_code, borrower=task.borrower,
        customer_no=task.customer.customer_no if task.customer else None,
        customer_name=task.customer.name if task.customer else None,
        drawdown_currency=task.drawdown_currency,
        drawdown_amount=float(task.drawdown_amount), status=task.status.value,
        needs_recheck=bool(task.needs_recheck),
        created_at=task.created_at,
        review_comment=task.review_comment,
        supplement_note=task.supplement_note,
    )


def _next_task_code(db: Session) -> str:
    """生成自增任务编号，格式 `YYYY-NNNN`（按自然年内序号递增）。

    以当前年份为前缀，取该年已有任务的最大序号 +1。无合同号依赖，纯库内自增。
    """
    import datetime as _dt

    year = _dt.datetime.now().year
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

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.post("/parse", response_model=ParseResult)
async def parse_documents(
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    # 仅业务经办人可上传解析
    user: User = Depends(require_role(Role.OPERATOR)),
):
    """上传材料 → 调用文件解析 Agent（当前为 mock）→ 返回 8 类单据识别字段。

    传输方式：标准 multipart/form-data，前端把 N 个文件以同名字段 `files`
    依次 append，后端 `list[UploadFile]` 自动收成文件数组（数量不限）。

    真实环境这里会把文件二进制转发给 OCR/LLM 解析服务；
    当前为 Mock——内容虽不参与识别，但会按批次落盘，使「定位原文」
    预览到的就是用户本次真实上传的 PDF，而非仓库自带样本。
    """
    import uuid
    from pathlib import Path

    from ..config import UPLOAD_DIR as _UPLOAD_DIR

    batch_id = uuid.uuid4().hex[:12]
    batch_dir = Path(_UPLOAD_DIR) / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)

    # 落盘：保存每个上传文件，记录供预览的相对 URL（/uploads/<批次>/<文件名>）
    saved: list[dict] = []
    for i, f in enumerate(files):
        raw_name = f.filename or f"未命名_{i + 1}.pdf"
        # 清洗文件名，避免路径穿越
        safe_name = Path(raw_name).name or f"file_{i + 1}.pdf"
        dest = batch_dir / safe_name
        content = await f.read()
        dest.write_bytes(content)
        saved.append({
            "filename": raw_name,
            "pdf_url": f"uploads/{batch_id}/{safe_name}",
        })

    if not saved:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="未收到任何文件")

    import asyncio
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, parse_files, saved)

    # 按识别出的借款人名称匹配客户主数据，作为客户号建议（经办人可在前端改选）
    borrower = result.get("suggested_borrower")
    if borrower:
        matched = (
            db.query(models.Customer)
            .filter(models.Customer.name == borrower)
            .first()
        )
        if not matched:
            # 名称精确匹配不到时退而求其次：模糊包含
            matched = (
                db.query(models.Customer)
                .filter(models.Customer.name.ilike(f"%{borrower}%"))
                .first()
            )
        if matched:
            result["suggested_customer_no"] = matched.customer_no
            result["suggested_customer_name"] = matched.name
    return result


@router.get("/dashboard", response_model=DashboardStats)
def dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(models.ReviewTask)
    # 经办人只统计自己提交的任务；审核人统计全部
    if user.role == Role.OPERATOR:
        q = q.filter_by(submitted_by=user.id)
    return DashboardStats(
        total_tasks=q.count(),
        pending=q.filter_by(status=TaskStatus.PENDING).count(),
        ai_reviewing=q.filter_by(status=TaskStatus.AI_REVIEWING).count(),
        to_recheck=q.filter_by(status=TaskStatus.TO_RECHECK).count(),
        need_supplement=q.filter_by(status=TaskStatus.NEED_SUPPLEMENT).count(),
        completed=q.filter_by(status=TaskStatus.COMPLETED).count(),
    )


@router.post("", response_model=TaskOut, status_code=201)
def create_task(
    payload: TaskCreate,
    db: Session = Depends(get_db),
    # 仅业务经办人可创建任务
    user: User = Depends(require_role(Role.OPERATOR)),
):
    # 任务编号由后端自增生成（YYYY-NNNN），避免依赖贷款合同号
    task_code = _next_task_code(db)

    # 关联客户（按客户号）。客户号可空：经办人未选定时任务不绑定客户。
    customer = None
    if payload.customer_no:
        customer = (
            db.query(models.Customer)
            .filter_by(customer_no=payload.customer_no)
            .first()
        )
        if not customer:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="客户号不存在")

    task = models.ReviewTask(
        task_code=task_code,
        customer_id=customer.id if customer else None,
        borrower=payload.borrower,
        drawdown_currency=payload.drawdown_currency,
        drawdown_amount=payload.drawdown_amount,
        submitted_by=user.id,
    )
    for d in payload.documents:
        task.documents.append(
            models.Document(
                doc_code=d.doc_code, type_code=d.type_code, fields=d.fields,
                pdf_file=d.pdf_file, field_sources=d.field_sources,
                field_confidences=d.field_confidences,
            )
        )
    db.add(task)
    db.flush()  # 拿到 task.id / documents，便于立即核对

    # 经办人上传即创建：创建后立即执行首次规则核对（基础数据），
    # 但任务状态为「待处理」，等待审核人启动智能审核。
    _run_and_persist(db, task)
    task.status = models.TaskStatus.PENDING
    task.needs_recheck = False

    db.commit()
    db.refresh(task)
    return _task_out(task)


@router.get("", response_model=list[TaskOut])
def list_tasks(
    mine: bool = False,
    customer_no: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(models.ReviewTask)
    # mine=true：仅返回当前经办人提交的任务（工作台 tab 筛选用）
    if mine:
        q = q.filter_by(submitted_by=user.id)
    # 按客户号筛选任务
    if customer_no:
        q = q.join(models.Customer).filter(models.Customer.customer_no == customer_no)
    tasks = q.order_by(models.ReviewTask.id.desc()).all()
    return [_task_out(t) for t in tasks]


def _get_task(db: Session, task_code: str) -> models.ReviewTask:
    task = db.query(models.ReviewTask).filter_by(task_code=task_code).first()
    if not task:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="任务不存在")
    return task


def _run_and_persist(db: Session, task: "models.ReviewTask") -> list:
    """对任务执行一次规则核对并落库（清空历史结果后重跑，幂等）。

    规则核对由编排器决定来源：对方 rule_check 服务 ready 则调对方，
    否则回退本地内置 rule_engine。返回实际落库（非 skip）的结果对象列表。
    调用方负责 commit。
    """
    db.query(models.CheckResult).filter_by(task_id=task.id).delete()
    results, source = run_rules(task, task.documents)
    persisted = []
    for r in results:
        if r.status.value == "skip":
            continue  # 不落库 skip，仅保留实际判定
        db.add(build_check_result(task, r))
        persisted.append(r)
    return persisted


@router.get("/{task_code}", response_model=TaskDetail)
def get_task_detail(
    task_code: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    task = _get_task(db, task_code)
    counts = {"pass": 0, "fail": 0, "warn": 0}
    for r in task.results:
        key = r.status.value if hasattr(r.status, "value") else str(r.status)
        if key in counts:
            counts[key] += 1
    return TaskDetail(
        id=task.id, task_code=task.task_code, borrower=task.borrower,
        customer_no=task.customer.customer_no if task.customer else None,
        customer_name=task.customer.name if task.customer else None,
        drawdown_currency=task.drawdown_currency,
        drawdown_amount=float(task.drawdown_amount), status=task.status.value,
        needs_recheck=bool(task.needs_recheck),
        created_at=task.created_at,
        review_comment=task.review_comment,
        supplement_note=task.supplement_note,
        documents=[
            {"id": d.id, "doc_code": d.doc_code,
             "type_code": d.type_code.value if hasattr(d.type_code, "value") else str(d.type_code),
             "fields": d.fields,
             "pdf_file": d.pdf_file,
             "field_sources": d.field_sources or {},
             "field_confidences": d.field_confidences or {}}
            for d in task.documents
        ],
        result_counts=counts,
    )


@router.post("/{task_code}/run", response_model=RunSummary)
def run_checks(
    task_code: str,
    db: Session = Depends(get_db),
    # 审核人员触发核对
    user: User = Depends(require_role(Role.REVIEWER)),
):
    task = _get_task(db, task_code)

    persisted = _run_and_persist(db, task)

    # 仅重跑规则核对，不改变任务状态（状态由智能审核/退回/完成驱动）
    task.needs_recheck = False
    db.commit()

    return RunSummary(
        task_code=task_code,
        counts=summarize(persisted),
        results=[_result_out(r) for r in task.results],
    )


def _mock_review_summary(task: "models.ReviewTask", feedback: str = "") -> dict[str, str]:
    counts = {"pass": 0, "fail": 0, "warn": 0}
    for result in task.results:
        key = result.status.value if hasattr(result.status, "value") else str(result.status)
        if key in counts:
            counts[key] += 1

    failed = [r for r in task.results if (r.status.value if hasattr(r.status, "value") else str(r.status)) == "fail"]
    warned = [r for r in task.results if (r.status.value if hasattr(r.status, "value") else str(r.status)) == "warn"]
    pass_review = not failed
    title = f"【境外贷款单据审核{'通过' if pass_review else '退回'}】{task.task_code} - {task.borrower}"

    issue_lines = []
    for index, result in enumerate(failed + warned, start=1):
        status_value = result.status.value if hasattr(result.status, "value") else str(result.status)
        status_name = {"fail": "不通过", "warn": "提示", "pass": "通过"}.get(status_value, status_value)
        suggestion = f"（建议：{result.suggestion}）" if result.suggestion else ""
        issue_lines.append(f"  {index}. [{status_name}] {result.rule_name}：{result.why}{suggestion}")

    amount = f"{task.drawdown_currency} {float(task.drawdown_amount):,.2f}"
    if pass_review:
        body = (
            f"您好，\n\n关于贷款审核任务 {task.task_code}（借款人：{task.borrower}，提款金额 {amount}）的单据审核已完成。\n\n"
            f"经规则核对与智能审核，未发现不通过项。"
            f"本次共有 {counts['pass']} 项规则通过，{counts['warn']} 项提示已记录，本次审核结论为：通过。\n\n"
            "相关材料已归档，如有疑问请回复本邮件。\n\n此致\n审核人员"
        )
    else:
        issues = "\n".join(issue_lines) or "  1. 存在需补充核实事项，请按审核意见处理。"
        body = (
            f"您好，\n\n关于贷款审核任务 {task.task_code}（借款人：{task.borrower}）的单据审核已完成，本次审核结论为：退回补件。\n\n"
            f"存在以下 {counts['fail']} 项不通过及 {counts['warn']} 项提示，请核实后重新提交：\n{issues}\n\n"
            "请在收到本邮件后尽快补充或更正相关材料。\n\n此致\n审核人员"
        )

    if feedback.strip():
        body = f"{body}\n\n已根据审核人改进意见调整：{feedback.strip()}"
    return {"title": title, "body": body, "remark": "mock summary_agent fallback"}


def _summary_out(task: "models.ReviewTask", summary: "models.ReviewSummary") -> ReviewSummaryOut:
    return ReviewSummaryOut(
        id=summary.id,
        task_code=task.task_code,
        version=summary.version,
        title=summary.title,
        body=summary.body,
        remark=summary.remark,
        is_current=summary.is_current,
        created_at=summary.created_at,
    )


def _generate_and_persist_summary(
    db: Session,
    task: "models.ReviewTask",
    user: User,
    feedback: str = "",
) -> "models.ReviewSummary":
    generated = fetch_summary(task.task_code, feedback=feedback) or _mock_review_summary(task, feedback=feedback)

    latest = (
        db.query(models.ReviewSummary)
        .filter(models.ReviewSummary.task_id == task.id)
        .order_by(models.ReviewSummary.version.desc())
        .first()
    )
    for existing in task.summaries:
        existing.is_current = False

    summary = models.ReviewSummary(
        task_id=task.id,
        version=(latest.version + 1) if latest else 1,
        title=generated["title"],
        body=generated["body"],
        remark=generated.get("remark") or (feedback.strip() or None),
        is_current=True,
        created_by=user.id,
    )
    db.add(summary)
    db.flush()
    return summary


@router.post("/{task_code}/summary/regenerate", response_model=ReviewSummaryOut)
def regenerate_review_summary(
    task_code: str,
    payload: SummaryGenerateIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(Role.REVIEWER)),
):
    task = _get_task(db, task_code)
    summary = _generate_and_persist_summary(db, task, user, feedback=(payload.feedback if payload else ""))
    db.commit()
    db.refresh(summary)
    return _summary_out(task, summary)


@router.patch("/{task_code}/documents/{doc_id}/fields", response_model=TaskDetail)
def update_document_fields(
    task_code: str,
    doc_id: int,
    payload: DocFieldsUpdateIn,
    db: Session = Depends(get_db),
    # 经办人与审核人均可更正抓取内容
    user: User = Depends(get_current_user),
):
    """更正某单据的字段抓取值（经办人/审核人皆可）。

    修改后：
    - 重建 fields dict 触发 JSON 列更新；
    - 立即自动重跑规则核对（无需手动触发），needs_recheck 保持 False；
    - 返回最新 TaskDetail（含刷新后的核对结果）。
    """
    task = _get_task(db, task_code)
    doc = next((d for d in task.documents if d.id == doc_id), None)
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="单据不存在")

    # 逐字段更正：写回对应 DocField 行（保留定位 bbox/page，标记 is_edited/manual）
    for upd in payload.updates:
        doc.update_field(upd.field_key, upd.value, is_edited=True)

    # 字段变更 → 立即自动重新核对（改完即触发）；保持当前任务状态不变
    db.flush()
    _run_and_persist(db, task)
    task.needs_recheck = False
    db.commit()
    db.refresh(task)

    return get_task_detail(task_code, db=db, user=user)


@router.post("/{task_code}/return", response_model=TaskOut)
def return_for_supplement(
    task_code: str,
    payload: StatusAction,
    db: Session = Depends(get_db),
    # 审核人退回，催促经办人补件
    user: User = Depends(require_role(Role.REVIEWER)),
):
    task = _get_task(db, task_code)
    task.status = models.TaskStatus.NEED_SUPPLEMENT
    task.review_comment = payload.comment or task.review_comment
    latest_seq = max((s.seq or 0 for s in task.supplements), default=0)
    db.add(models.Supplement(
        task_id=task.id,
        seq=latest_seq + 1,
        require_note=task.review_comment,
        status="requested",
        required_by=user.id,
    ))
    db.commit()
    db.refresh(task)
    return _task_out(task)


@router.post("/{task_code}/complete", response_model=TaskOut)
def complete_task(
    task_code: str,
    payload: StatusAction,
    db: Session = Depends(get_db),
    # 审核人确认通过，归档
    user: User = Depends(require_role(Role.REVIEWER)),
):
    task = _get_task(db, task_code)
    task.status = models.TaskStatus.COMPLETED
    db.commit()
    db.refresh(task)
    return _task_out(task)


@router.post("/{task_code}/supplement", response_model=TaskDetail)
async def supplement_task(
    task_code: str,
    files: list[UploadFile] = File(...),
    note: str = Form(""),
    db: Session = Depends(get_db),
    # 仅业务经办人可补件
    user: User = Depends(require_role(Role.OPERATOR)),
):
    """经办人补件：一次补件可上传一个或多个文件。

    上传的补件文件先落盘并 OCR/抽取为新的 t_doc 记录，统一挂到本次
    t_supplement 批次下；随后对整个任务重新执行规则核对。
    """
    import asyncio
    import datetime as _dt
    import uuid
    from pathlib import Path

    from ..config import UPLOAD_DIR as _UPLOAD_DIR

    task = _get_task(db, task_code)
    if task.status != models.TaskStatus.NEED_SUPPLEMENT:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="仅「待补件」的任务可以补件")
    if not files:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="请至少上传一个补件文件")

    batch_id = uuid.uuid4().hex[:12]
    batch_dir = Path(_UPLOAD_DIR) / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)

    saved: list[dict] = []
    for i, f in enumerate(files):
        raw_name = f.filename or f"补件_{i + 1}.pdf"
        safe_name = Path(raw_name).name or f"file_{i + 1}.pdf"
        dest = batch_dir / safe_name
        content = await f.read()
        if not content:
            continue
        dest.write_bytes(content)
        saved.append({"filename": raw_name, "pdf_url": f"uploads/{batch_id}/{safe_name}"})

    if not saved:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="补件文件为空")

    loop = asyncio.get_event_loop()
    parsed = await loop.run_in_executor(None, parse_files, saved)
    parsed_docs = parsed.get("documents") or []
    if not parsed_docs:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="补件文件 OCR 未识别到有效单据")

    supplement = next(
        (s for s in sorted(task.supplements, key=lambda item: item.seq or 0, reverse=True)
         if s.status == "requested"),
        None,
    )
    if supplement is None:
        latest_seq = max((s.seq or 0 for s in task.supplements), default=0)
        supplement = models.Supplement(
            task_id=task.id,
            seq=latest_seq + 1,
            require_note=task.review_comment,
            status="requested",
        )
        db.add(supplement)

    supplement.supply_note = note.strip() or None
    supplement.status = "supplied"
    supplement.supplied_by = user.id
    supplement.supply_time = _dt.datetime.utcnow()
    db.flush()

    existing_doc_codes = {d.doc_code for d in task.documents}
    for index, doc_in in enumerate(parsed_docs, start=1):
        parsed_fields = doc_in.get("fields") or []
        fields = {f.get("key"): f.get("value") for f in parsed_fields if f.get("key")}
        field_sources = {
            f.get("key"): f.get("source")
            for f in parsed_fields
            if f.get("key") and f.get("source")
        }
        field_confidences = {
            f.get("key"): f.get("confidence")
            for f in parsed_fields
            if f.get("key") and f.get("confidence") is not None
        }
        parsed_doc_code = doc_in.get("doc_code") or f"S{supplement.seq}-{index}"
        doc_code = parsed_doc_code
        if doc_code in existing_doc_codes:
            doc_code = f"{parsed_doc_code}-S{supplement.seq}"
        existing_doc_codes.add(doc_code)
        task.documents.append(
            models.Document(
                doc_code=doc_code,
                type_code=doc_in.get("type_code"),
                fields=fields,
                pdf_file=doc_in.get("pdf_file"),
                field_sources=field_sources,
                field_confidences=field_confidences,
                supplement_id=supplement.id,
            )
        )

    task.supplement_note = note.strip() or task.supplement_note
    task.status = models.TaskStatus.PENDING
    db.flush()
    _run_and_persist(db, task)
    task.needs_recheck = False

    db.commit()
    db.refresh(task)
    return get_task_detail(task_code, db=db, user=user)


# ======================= 智能审核 Agent =======================
@router.get("/{task_code}/ai/session", response_model=AISession)
def ai_session(
    task_code: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """读取已落库的智能审核需处理项，用于页面刷新后回显 t_review_todo。"""
    task = _get_task(db, task_code)
    return AISession(task_code=task_code, **build_session(db, task))


@router.post("/{task_code}/ai/start", response_model=AISession)
def ai_start(
    task_code: str,
    db: Session = Depends(get_db),
    # 智能审核由审核人员发起
    user: User = Depends(require_role(Role.REVIEWER)),
):
    """启动智能处理：调用对方外部智能审核服务（只传 task_code），
    由对方产出需处理项（风险 / 人工处理 / 执行失败事件），落库 t_review_todo 并返回。

    对方未配置 / 不可用时返回空需处理项，流程不阻断。
    """
    task = _get_task(db, task_code)

    # 启动智能审核 → 任务进入「智能审核中」
    if task.status != models.TaskStatus.COMPLETED:
        task.status = models.TaskStatus.AI_REVIEWING

    # 调外部服务取需处理项 + 落库 t_review_todo，随后生成第一版回复邮件 summary
    session = run_review(db, task)
    summary = _generate_and_persist_summary(db, task, user)
    db.commit()
    db.refresh(task)
    db.refresh(summary)

    return AISession(task_code=task_code, summary=_summary_out(task, summary), **session)


@router.post("/{task_code}/ai/complete", response_model=TaskOut)
def ai_complete(
    task_code: str,
    db: Session = Depends(get_db),
    # 智能审核播放完成后，由审核人端触发
    user: User = Depends(require_role(Role.REVIEWER)),
):
    """智能审核完成：生成需处理队列后，任务进入「待复核」。

    无论需处理队列是否为空都停在「待复核」，由审核人手动点「完成」归档。
    """
    task = _get_task(db, task_code)
    if task.status not in (models.TaskStatus.COMPLETED, models.TaskStatus.NEED_SUPPLEMENT):
        task.status = models.TaskStatus.TO_RECHECK
        db.commit()
        db.refresh(task)
    return _task_out(task)


@router.post("/{task_code}/ai/resolve", response_model=AIResolveOut)
def ai_resolve(
    task_code: str,
    payload: AIResolveIn,
    db: Session = Depends(get_db),
    # 审核人对需处理项回复意见
    user: User = Depends(require_role(Role.REVIEWER)),
):
    """审核人处置某需处理项（t_review_todo 里由智能审核产生的事件）：
      - accept：确认无实质影响 / 外部核验通过
      - keep  ：保留异常
      - ack   ：已知悉、记录在案
    仅更新 handle_status / review_opinion，返回处置后的最新未处置计数。
    """
    import datetime as _dt
    task = _get_task(db, task_code)
    todo = (
        db.query(models.ReviewTodo)
        .filter_by(task_id=task.id, rule_id=payload.pending_id)
        .first()
    )
    if not todo:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="需处理项不存在")

    todo.handle_status = payload.kind            # accept / keep / ack
    todo.review_opinion = payload.comment or None
    todo.handled_by = user.id
    todo.handle_time = _dt.datetime.utcnow()
    db.commit()
    db.refresh(task)

    # 最新未处置计数（按事件类型）
    counts = build_session(db, task)["counts"]

    return AIResolveOut(
        pending_id=payload.pending_id,
        kind=payload.kind,
        new_status=todo.handle_status,
        counts=counts,
    )


@router.get("/{task_code}/results", response_model=list[CheckResultOut])
def get_results(
    task_code: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    task = _get_task(db, task_code)
    rows = db.query(models.CheckResult).filter_by(task_id=task.id).all()
    return [_result_out(r) for r in rows]
