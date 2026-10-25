"""智能审核编排（对应时序图中的 ORC 流程编排）。

点「开始智能处理」后的职责：
  1) 调用对方同事的外部智能审核服务（review_agent_client，只传 task_code），
     由对方产出一系列「需处理项」——风险事件 / 人工处理事件 / 执行失败事件；
  2) 把需处理项落库到 t_review_todo（审核人可在页面逐项处置、留痕）；
  3) 返回需处理项供前端展示（不再有关联归集树 / Agent 思考流的前端占位）。

对方服务与本服务同机不同端口；对方可通过本平台暴露的只读接口
（routers/integration.py）按 task 查询全部 t_doc_field，因此这里只传 task_code。

对方未配置 / 不可用时返回空需处理项，流程不阻断（任务仍可进入「待复核」）。
"""
from __future__ import annotations

from typing import Any

from . import models
from .review_agent_client import fetch_events

# 需处理项类型中文名（与前端 EVENT_TYPE_NAME 对应）
EVENT_TYPE_NAME = {
    "risk":    "风险事件",
    "manual":  "人工处理事件",
    "failure": "执行失败事件",
}

# 需处理项 → t_review_todo.todo_type（库里 todo_type 字段）
_TODO_TYPES = ("risk", "manual", "failure")


def run_review(db, task: "models.ReviewTask") -> dict[str, Any]:
    """执行一次智能审核：调外部服务取需处理项 → 落库 t_review_todo → 返回会话数据。

    幂等：每次重跑先清掉该任务由智能审核产生的旧 todo（todo_type ∈ risk/manual/failure），
    再写入本次结果（重跑即重新研判，旧处置意见一并清除）。
    """
    # 1) 调对方外部智能审核服务（只传 task_code）
    events = fetch_events(task.task_code)
    if not events:
        # 对方 review_agent 的 health/API 暂未实现，这里仅 mock 接口返回数据用于联调展示。
        events = [
            {
                "id": "MOCK-RISK-001",
                "event_type": "risk",
                "title": "交易背景需进一步核验",
                "description": "智能审核服务返回风险事件：当前交易涉及跨境付款，请复核合同、发票、报关单与收款方信息的一致性。",
                "suggestion": "请审核人员结合客户历史交易与原始单据确认贸易背景真实性。",
                "dimension": "C",
                "severity": "high",
            },
            {
                "id": "MOCK-MANUAL-001",
                "event_type": "manual",
                "title": "大额提款需人工确认",
                "description": "智能审核服务返回人工处理事件：提款金额达到人工复核阈值，需要审核人员确认授信余额与付款安排。",
                "suggestion": "请确认提款金额、授信额度、付款路径和放款条件后再继续处理。",
                "dimension": "A",
                "severity": "medium",
            },
            {
                "id": "MOCK-FAILURE-001",
                "event_type": "failure",
                "title": "外部智能审核服务暂不可用",
                "description": "mock 返回执行失败事件：对方同事的 review_agent health/API 当前尚未实现，系统暂以模拟数据完成前端联调。",
                "suggestion": "待 review_agent 服务完成后，配置 REVIEW_AGENT_BASE_URL 并重新发起智能处理。",
                "dimension": "F",
                "severity": "low",
            },
        ]

    # 2) 清旧 + 落库到 t_review_todo
    db.query(models.ReviewTodo).filter(
        models.ReviewTodo.task_id == task.id,
        models.ReviewTodo.todo_type.in_(_TODO_TYPES),
    ).delete(synchronize_session=False)

    for e in events:
        etype = e["event_type"] if e["event_type"] in _TODO_TYPES else "manual"
        db.add(models.ReviewTodo(
            task_id=task.id,
            todo_type=etype,
            rule_id=e["id"],
            title=e["title"],
            dimension=e.get("dimension") or None,
            description=e.get("description") or None,
            suggestion=e.get("suggestion") or None,
            detail={"severity": e.get("severity") or "", "event_type": etype},
            handle_status="pending",
        ))
    db.flush()

    return build_session(db, task)


def build_session(db, task: "models.ReviewTask") -> dict[str, Any]:
    """据库中 t_review_todo（智能审核类）组装前端会话数据：events + counts。"""
    events: list[dict[str, Any]] = []
    counts = {"risk": 0, "manual": 0, "failure": 0}
    for todo in _review_todos(db, task):
        etype = (todo.detail or {}).get("event_type") or todo.todo_type
        if etype not in EVENT_TYPE_NAME:
            etype = "manual"
        if (todo.handle_status or "pending") == "pending":
            counts[etype] = counts.get(etype, 0) + 1
        events.append({
            "id": todo.rule_id or f"TODO-{todo.id}",
            "event_type": etype,
            "title": todo.title,
            "description": todo.description or "",
            "suggestion": todo.suggestion or "",
            "dimension": todo.dimension or "",
            "severity": (todo.detail or {}).get("severity", ""),
            "status": todo.handle_status or "pending",
        })
    return {"events": events, "counts": counts}


def _review_todos(db, task: "models.ReviewTask") -> list["models.ReviewTodo"]:
    """该任务由智能审核产生的需处理项（todo_type ∈ risk/manual/failure）。"""
    return (
        db.query(models.ReviewTodo)
        .filter(
            models.ReviewTodo.task_id == task.id,
            models.ReviewTodo.todo_type.in_(_TODO_TYPES),
        )
        .order_by(models.ReviewTodo.id.asc())
        .all()
    )
