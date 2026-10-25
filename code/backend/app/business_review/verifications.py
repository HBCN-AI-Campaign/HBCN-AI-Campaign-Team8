"""人工核实层：与机器回执 `_parsing` 严格分离的人工终态记录。

设计契约见 `docs/business-review/人工核实层-接口设计-20261025.md`（架构师已确认）：

- `_parsing` 是**不可变机器证据**，建单后任何代码都不得改写；
- 本层**追加式**：同一 (单据, 字段) 再核实 = 新增一条，读当前态取 `id desc` 第一条
  （不按时间戳——同秒并发会乱），历史行保留，**不许无痕覆盖**；
- `status` 只允许 `confirmed` / `absent_in_source` / `masked_in_source`，
  且后两者**只解除"阻断比对"、不得作为通过依据**（消费该字段的规则应给 WARN/未核验）；
- 只能由**受鉴权的人工端点**写入；解析代码不得写本表。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .. import models
from ..models import VerificationStatus

# absent_*/masked_* 必须带出处；confirmed 可空
_REQUIRE_SOURCE_REF = {VerificationStatus.ABSENT_IN_SOURCE, VerificationStatus.MASKED_IN_SOURCE}

_VALID = {s.value for s in VerificationStatus}


def parse_status(raw: str) -> VerificationStatus:
    if raw not in _VALID:
        raise ValueError(f"核实状态只能是 {'/'.join(sorted(_VALID))}")
    return VerificationStatus(raw)


def validate(status: VerificationStatus, source_ref: str) -> None:
    """写前校验：absent_*/masked_* 必须给出处。路由可先整批校验再落库，避免半写。"""
    if status in _REQUIRE_SOURCE_REF and not (source_ref or "").strip():
        raise ValueError(
            f"{status.value} 必须给出处（source_ref）：原件不存在请填规格出处（如 "
            "字段识别（授信部分）.xlsx sheet1!A2:A16）；被 mask 请填组织方补足来源"
        )


def record(
    db: Session,
    *,
    task: models.ReviewTask,
    doc_id: int,
    field_key: str,
    status: VerificationStatus,
    basis_note: str = "",
    source_ref: str = "",
    actor: models.User,
) -> models.FieldVerification:
    """追加一条核实记录（永不覆盖历史）。返回新记录。"""
    validate(status, source_ref)
    row = models.FieldVerification(
        task_id=task.id,
        doc_id=doc_id,
        field_key=field_key,
        status=status,
        basis_note=(basis_note or "").strip(),   # 理由可空但必须留痕
        source_ref=(source_ref or "").strip(),
        actor_id=actor.id,
    )
    db.add(row)
    db.flush()
    return row


def latest_by_field(db: Session, task_id: int) -> dict[tuple[int, str], models.FieldVerification]:
    """当前有效态：每个 (doc_id, field_key) 取 id 最大的一条。"""
    rows = (
        db.query(models.FieldVerification)
        .filter_by(task_id=task_id)
        .order_by(models.FieldVerification.id.desc())
        .all()
    )
    latest: dict[tuple[int, str], models.FieldVerification] = {}
    for row in rows:
        latest.setdefault((row.doc_id, row.field_key), row)   # 先到的是 id 最大的
    return latest


def resolved_keys(db: Session, task_id: int) -> set[tuple[int, str]]:
    """门禁/规则两侧共用的"减去已核实字段"集合。

    契约：字段"已解决"＝机器状态 accepted/confirmed **或** 本层有记录。
    本函数只提供后半边；前半边仍在机器回执里。门禁的实现公式见设计 §一。
    """
    return set(latest_by_field(db, task_id).keys())


def history_for(db: Session, task_id: int, doc_id: int, field_key: str) -> list[models.FieldVerification]:
    """某字段的全部历史（追加式，时间顺序）——供审计与界面展示。"""
    return (
        db.query(models.FieldVerification)
        .filter_by(task_id=task_id, doc_id=doc_id, field_key=field_key)
        .order_by(models.FieldVerification.id.asc())
        .all()
    )