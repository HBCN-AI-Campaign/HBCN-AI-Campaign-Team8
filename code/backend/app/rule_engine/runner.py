"""规则执行器：对一个任务的单据集合运行全部已注册规则。

门禁语义（2026-10-25 调整，依架构师会话裁定 A）：
  - **只在整批单据都没有解析回执（每份都带 `NO_SERVER_PARSING_RECEIPT`）时整体停摆**，
    此时只给 PARSING_READY。
    「无解析回执」按代码自己的表示判定（`app/parsing/jobs.py:91` 建单时写入
    `document_errors=["NO_SERVER_PARSING_RECEIPT"]`）；**没有 `_parsing` 的单据视为
    已核实的手工/历史单据**（与本仓既有用例 `test_missing_payment_document_blocks_amount_chain_at_api`
    的构造口径一致：该用例正是靠移除 `_parsing` 来表示"已核实"）。
  - 其余情况**照跑全部规则**；`PARSING_READY` / `FACILITY_APPLICABILITY` 都降级为
    结果列表里的**一条 WARN**，不再作为唯一输出。
  - **输入取自未核实字段的规则降级为 WARN（"无法比较"）**，不得 PASS、不得 FAIL。
    依据：`AGENTS.md:25`「不得伪造框或把未核实字段当成通过」、
    `AGENTS.md:40`「不得绕过强规则、访问控制、缺失必需证据或明确的未核验阻断」。
  - 未核实判定是**逐单据 + 逐字段**的。对无法归因到具体字段的读取路径
    （批量读取 `items()/values()/迭代/dict()/**`、以及页面级 `document_errors`）
    **fail-closed**：按"整份单据已被触碰"处理，宁可降级也不能漏放一个 PASS。

> 作废说明：`docs/business-review/人工核实层-接口设计-20261025.md` §九 那句「即使字段全核实完，
> 门禁仍会整任务早退」是**旧门禁语义、写于本次改动之前**，**已按新四条要求作废**——
> 本实现不再整体早退，`document_errors` 只导致"该单据字段不得判 PASS"并留一条 WARN。

**人工核实层（已接线，2026-10-25）**：未核实字段按契约消费业务审核线的人工核实层——
`confirmed` / `absent_in_source` / `masked_in_source` **解除阻塞**，后两者**不得升格为通过**；
`document_errors` **不在可解除之列**。当前态取 `FieldVerification.id` 最大者。

**不触发查询的契约（架构师 2026-10-25，硬要求）**：规则层**只读已随对象加载好的**
`Document.field_verifications`——SQLAlchemy relationship 默认惰性加载，直接 `getattr`
会发一条 SELECT，那就违背"规则层不掺 DB/HTTP"。故**先用 `inspect(obj).unloaded` 判断该属性
是否已加载，未加载就按"无核实记录"跳过**；**由调用方负责 eager-load**
（`selectinload` / `joinedload`）。`run_all` 路径内**查询数必须为 0**（有回归用例断言）。
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping

from . import rules as _rules  # noqa: F401  触发 @register 注册
from .base import RULES, DocBundle, RuleResult, Status

# 逐字段未核实的两个来源（`app/parsing/jobs.py:120-138` 建单时写入）
_UNRESOLVED_KEYS = ("unresolved_required", "unresolved_fields")

# 建单时未取得服务器解析回执的标记（`app/parsing/jobs.py:91`）
_NO_RECEIPT_MARKER = "NO_SERVER_PARSING_RECEIPT"

# 人工核实层：三种终态都算"已解决"（不再阻塞门禁）
_VERIFICATION_RESOLVED = {"confirmed", "absent_in_source", "masked_in_source"}
# 其中这两种是"原件无此字段 / 被 mask"的终态：不得升格为通过
_VERIFICATION_NO_PASS = {"absent_in_source", "masked_in_source"}


class _DocTracker:
    """一份单据的"不得判 PASS"字段集合 + 本次规则读过什么。"""

    __slots__ = ("doc_code", "no_pass", "terminal", "seen", "whole")

    def __init__(self, doc_code: str, no_pass: set, terminal: set | None = None):
        self.doc_code = doc_code
        self.no_pass = no_pass
        # 其中"已声明原件不存在"（终态 absent_in_source / masked_in_source）的字段：
        # 与"尚未核实"的下一步动作完全不同（前者不必再找、后者要去核实/补件），故分开记。
        self.terminal = terminal or set()
        self.seen: set = set()
        self.whole = False  # 出现过无法归因到具体字段的批量读取

    def reset(self) -> None:
        self.seen.clear()
        self.whole = False

    def hits(self) -> tuple[set, set]:
        """(尚未核实的字段, 已声明原件不存在的字段)；批量读取按"整份"计（fail-closed）。"""
        if not self.no_pass:
            return set(), set()
        if self.whole:
            return set(self.no_pass - self.terminal), set(self.terminal)
        return set(self.seen & (self.no_pass - self.terminal)), set(self.seen & self.terminal)

    @property
    def touched_unverified(self) -> bool:
        unverified, terminal = self.hits()
        return bool(unverified or terminal)


class _TrackedFields(Mapping):
    """字段视图：记录读取路径；批量路径一律按"整份触碰"处理（fail-closed）。

    刻意**不继承 dict**：`dict(fields)`、`**fields`、`.items()`、迭代都会走
    Mapping 协议（`keys()`/`__getitem__`/`__iter__`），从而被记到，不会静默漏记。
    """

    def __init__(self, data, tracker: _DocTracker):
        self._data = dict(data)
        self._tracker = tracker

    def __getitem__(self, key):
        self._tracker.seen.add(key)
        return self._data[key]

    def get(self, key, default=None):
        self._tracker.seen.add(key)
        return self._data.get(key, default)

    def __bool__(self):
        # 只判"是否为空"（规则里大量 `if not fol:` 这类前置守卫）不暴露任何字段值，
        # 因此不计入"整份被触碰"；批量读取（迭代 / items / values / dict() / **）才计。
        # 显式 len() 仍按"整份被触碰"处理（保守）。
        return bool(self._data)

    def __iter__(self):
        self._tracker.whole = True
        return iter(self._data)

    def __len__(self):
        self._tracker.whole = True
        return len(self._data)

    def with_extra(self, extra: dict) -> "_TrackedFields":
        """派生一份带附加键的同源视图（保持同一个 tracker）。"""
        return _TrackedFields({**self._data, **extra}, self._tracker)


def _status_text(value) -> str:
    return value.value if hasattr(value, "value") else ("" if value is None else str(value))


def _loaded_verifications(d) -> list:
    """只读**已随对象加载好**的 `field_verifications`；**未加载则按"无记录"跳过**。

    SQLAlchemy relationship 默认惰性加载——直接 getattr 会发一条 SELECT。规则层不得
    触发查询，故先看 `inspect(obj).unloaded`：属性未加载就返回空，由**调用方 eager-load**。
    非 ORM 对象（用例里的 SimpleNamespace）inspect 会失败 → 退化为纯属性读（不涉及 DB）。
    """
    try:
        from sqlalchemy import inspect as sa_inspect
        state = sa_inspect(d)
    except Exception:
        return list(getattr(d, "field_verifications", None) or [])
    if "field_verifications" in getattr(state, "unloaded", ()):
        return []
    return list(getattr(d, "field_verifications", None) or [])


def _verification_latest(documents: list) -> dict[int, dict[str, str]]:
    """人工核实层当前态：单据下标 → {字段 key: 最新 status}（取 id 最大的一条）。"""
    latest: dict[int, dict[str, str]] = {}
    for idx, d in enumerate(documents):
        rows: list[tuple[float, str, str]] = []
        for record in _loaded_verifications(d):
            key = str(getattr(record, "field_key", "") or "")
            status = _status_text(getattr(record, "status", None))
            if not key or status not in _VERIFICATION_RESOLVED:
                continue
            try:
                record_id = float(getattr(record, "id", 0) or 0)
            except (TypeError, ValueError):
                record_id = 0.0
            rows.append((record_id, key, status))
        per_field: dict[str, str] = {}
        for _, key, status in sorted(rows, key=lambda row: row[0]):
            per_field[key] = status  # 按 id 升序覆盖，最后一条即当前态
        latest[idx] = per_field
    return latest


def _field_state(fields: dict, verification: dict[str, str]) -> tuple[set[str], set[str]]:
    """一份单据的 (仍然阻塞门禁的字段, 不得判 PASS 的字段)。

    返回二元组是**既有契约**（业务审核线的 `test_field_verifications` 直接消费它），不要改形状。
    另需"已声明原件不存在"的字段时用 `_terminal_fields()`。
    """
    parsing = fields.get("_parsing") or {}
    blocking: set[str] = set()
    for key in _UNRESOLVED_KEYS:
        blocking.update(str(value) for value in (parsing.get(key) or []))
    # 回执字段值与 audit 记录不一致（建单后被改过）：回执对它的判定已失效
    blocking.update(
        key for key, audit in (parsing.get("fields") or {}).items()
        if fields.get(key) != (audit or {}).get("final_value")
    )
    verified_resolved = {key for key, status in verification.items() if status in _VERIFICATION_RESOLVED}
    blocking -= verified_resolved

    no_pass: set[str] = set(blocking)
    # 终态（原件无 / 被 mask）：解除阻断，但不得升格为通过
    no_pass.update(key for key, status in verification.items() if status in _VERIFICATION_NO_PASS)
    # 页面级错误不可解除（回执不可抹）→ 该单据所有字段都不得 PASS
    if parsing.get("document_errors"):
        no_pass.update(key for key in fields if not key.startswith("_"))
    else:
        # 人工已确认的字段可以正常判 PASS
        no_pass -= {key for key, status in verification.items() if status == "confirmed"}
    return blocking, no_pass


def _terminal_fields(verification: dict[str, str]) -> set[str]:
    """"已声明原件不存在"（终态 absent_in_source / masked_in_source）的字段。

    归因文案要把这类与"尚未核实"分开说：前者**不必再找**、不属于"待补件"，后者要去核实。
    """
    return {key for key, status in verification.items() if status in _VERIFICATION_NO_PASS}


def build_bundle(documents: list, trackers: dict[int, _DocTracker] | None = None) -> DocBundle:
    """把 ORM Document 列表转成按 type_code 分组的 DocBundle。

    给了 trackers（按 documents 下标建）时，字段字典换成可追踪视图。
    """
    by_type: dict[str, list[dict]] = defaultdict(list)
    meta_by_type: dict[str, list[dict]] = defaultdict(list)
    for idx, d in enumerate(documents):
        # 文档类对象可能不带 type_code（例如只构造 fields 的用例）；缺省时归到空类型，
        # 规则会自然跳过，而不是让整批 run_all 崩掉。
        raw_type = getattr(d, "type_code", None)
        type_code = raw_type.value if hasattr(raw_type, "value") else ("" if raw_type is None else str(raw_type))
        fields = d.fields or {}
        # Rules receive the server-owned projection values. Keep the legacy flat
        # shape for compatibility, but mask missing/conflicting targets so a rule
        # cannot silently consume an unverified source value.
        from ..parsing.rule_fields import project_rule_fields
        fields = dict(fields)
        projection = fields.get("_rule_fields")
        if not isinstance(projection, dict):
            projection = project_rule_fields(type_code, fields)
            fields["_rule_fields"] = projection
        for rule_field, entry in projection.items():
            if not isinstance(entry, dict):
                continue
            status = entry.get("status")
            if status in {"missing", "conflict"}:
                fields[rule_field] = None
            elif entry.get("source_field_keys") and entry.get("value") is not None:
                fields[rule_field] = entry.get("value")
        if trackers is not None:
            by_type[type_code].append(_TrackedFields(fields, trackers[idx]))
        else:
            by_type[type_code].append(fields)
        meta_by_type[type_code].append({
            "doc_id": getattr(d, "id", None),
            "doc_code": getattr(d, "doc_code", None),
            "pdf_file": getattr(d, "pdf_file", None),
            "field_sources": getattr(d, "field_sources", None) or {},
        })
    return DocBundle(by_type=dict(by_type), meta_by_type=dict(meta_by_type))


def _parsing_ready(pending: list[str]) -> RuleResult:
    return RuleResult(
        "PARSING_READY", "原件识别待核实", "F", Status.WARN,
        why="以下单据存在未决识别字段或不完整页面：" + "、".join(pending) +
            "；业务规则已照跑，取自这些单据未核实字段的规则判为未核验。",
        suggestion="先核实识别问题或补充原件；未核实金额不得当作0，也不得据此判通过。",
    )


def _facility_applicability(issues: list) -> RuleResult:
    return RuleResult(
        "FACILITY_APPLICABILITY", "本次提款与授信关联待核实", "A", Status.WARN,
        why="；".join(str(i.get("message")) for i in issues if isinstance(i, dict)),
        suggestion="对照提款指令及FOL核实主体、授信品种、组额度和币种；"
                   "不能使用集团总额度或静态限额推定可用余额。",
    )


def _unverified_result(result: RuleResult, tainted: list) -> RuleResult:
    """把取自未核实/终态字段的判定降级为"无法比较"的 WARN。

    **两种阻断原因分开表述**（审核员下一步动作不同）：
      - 字段**尚未核实**（机器未定论 / 人还没核）→ 去核实或要求补件；
      - 字段**已声明原件不存在**（终态）→ 原件确实没有，**不必再找**，不属于"待补件"。
    两者同时存在时并列列出，可区分。**只改文案与归因，判定/状态/聚合不变。**
    """
    unverified_docs = [code for code, unverified, _ in tainted if unverified]
    terminal_docs = [code for code, _, terminal in tainted if terminal]
    parts = []
    if unverified_docs:
        parts.append(f"取自「尚未核实」字段的单据（{'、'.join(unverified_docs)}）："
                     f"该字段尚未核实，无法比较")
    if terminal_docs:
        parts.append(f"取自「已声明原件不存在」字段的单据（{'、'.join(terminal_docs)}）："
                     f"该字段已声明原件不存在，无法比较（不属于「待补件」范畴，无需再找）")
    if len(parts) == 2:
        suggestion = "先核实「尚未核实」的字段；「已声明原件不存在」的字段无需补件。"
    elif terminal_docs:
        suggestion = "该字段已声明原件不存在，无需补件；如需更改该终态请走人工核实入口。"
    else:
        suggestion = result.suggestion or "先在原件上核实相关字段，再重跑规则。"
    return RuleResult(
        result.rule_id, result.rule_name, result.dimension, Status.WARN,
        why=f"{'；'.join(parts)}。未核验不得当作通过。原判在被核实前不成立：{result.why}",
        suggestion=suggestion,
        detail=result.detail,
        automation_blocked=True,
    )


def run_all(documents: list) -> list[RuleResult]:
    """按注册顺序执行所有规则，返回结果列表（SKIP 的也保留以便排查）。"""
    verification = _verification_latest(documents)
    pending: list[str] = []
    trackers: dict[int, _DocTracker] = {}
    without_receipt = 0
    for idx, d in enumerate(documents):
        fields = d.fields or {}
        parsing = fields.get("_parsing") or {}
        if _NO_RECEIPT_MARKER in (parsing.get("document_errors") or []):
            without_receipt += 1
        doc_code = getattr(d, "doc_code", None) or "未命名单据"
        blocking, no_pass = _field_state(fields, verification.get(idx, {}))
        trackers[idx] = _DocTracker(doc_code, no_pass, _terminal_fields(verification.get(idx, {})))
        if blocking or parsing.get("document_errors"):
            pending.append(doc_code)

    # 门禁：整批单据都没拿到解析回执时，才维持整体停摆（唯一输出）
    if documents and without_receipt == len(documents):
        return [_parsing_ready([getattr(d, "doc_code", None) or "未命名单据" for d in documents])]

    results: list[RuleResult] = []
    if pending:
        results.append(_parsing_ready(pending))

    # 授信关联（门禁②）：不再整体早退，未 ready 时降为一条 WARN，规则照跑；
    # 且 FOL 的字段按不得判 PASS 处理，使"依赖授信关联结果的规则"落到 WARN。
    facility_context = None
    facility_candidates = [
        d for d in documents
        if "borrowers" in (((d.fields or {}).get("_parsing") or {}).get("fields") or {})
    ]
    if facility_candidates:
        from ..parsing.facility import analyze_facility, saved_selection, verified_dtos
        stored = [((d.fields or {}).get("_parsing") or {}).get("facility_context") for d in documents]
        stored = [c for c in stored if c]
        try:
            context = analyze_facility(
                verified_dtos(documents), saved_selection(documents),
                stored[0].get("task_request") if stored else None,
            )
        except ValueError:
            context = {"status": "needs_review",
                       "issues": [{"message": "授信关联候选已变化，请重新核对并确认。"}]}
        if context.get("status") != "ready":
            results.append(_facility_applicability(context.get("issues") or []))
            for idx, d in enumerate(documents):
                fields = d.fields or {}
                if "borrowers" in (((fields.get("_parsing") or {}).get("fields")) or {}):
                    trackers[idx].no_pass.update(k for k in fields if not k.startswith("_"))
        else:
            facility_context = context

    bundle = build_bundle(documents, trackers)
    if facility_context is not None:
        fol = bundle.by_type.get("FACILITY_LETTER", [{}])[0]
        if isinstance(fol, _TrackedFields):
            bundle.by_type["FACILITY_LETTER"][0] = fol.with_extra({"_facility_context": facility_context})
        else:
            bundle.by_type["FACILITY_LETTER"][0] = {**fol, "_facility_context": facility_context}

    for rule in RULES:
        for tracker in trackers.values():
            tracker.reset()
        result = rule.evaluate(bundle)
        tainted = []
        for tracker in trackers.values():
            unverified, terminal = tracker.hits()
            if unverified or terminal:
                tainted.append((tracker.doc_code, unverified, terminal))
        if tainted and result.status in (Status.PASS, Status.FAIL, Status.WARN):
            result = _unverified_result(result, tainted)
        results.append(result)
    return results


def summarize(results: list[RuleResult]) -> dict:
    counts = {"pass": 0, "fail": 0, "warn": 0, "skip": 0}
    for r in results:
        counts[r.status.value] += 1
    return counts
