"""Deterministic facts and calculations for C1 initial review.

2026-10-26: working values, source, quality and human verification are separate.
Quality warnings remain diagnostics; they neither mask actual selected values
nor replace calculated pass/fail with an unverified WARN. All independent rules
run even without complete receipts. Pure rule evaluation never issues SQL/HTTP;
callers eager-load human assertions, preserve task/version boundaries, and send
original calculations plus quality context to C1. Final approval is separate.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping

from . import rules_v2 as _rules  # noqa: F401  触发 @register 注册（明细规则 v2）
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
    """一份单据的"不得判 PASS"字段集合 + 本次规则读过什么。

    2026-10-26 共识后：`run_all` **不再**用 `hits()`/`no_pass` 把判定降级为未核验
    （见文件顶部说明）。`seen`/`reset` 仍由 `build_bundle` 的 `_TrackedFields` 记录，
    供字段键守卫与诊断；`hits()`/`touched_unverified` 保留为追踪器的读取 API，
    当前无生产消费方，供后续按需读取，勿据此恢复旧降级。
    """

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
    """Only current value/source-bound assertions; no implicit SQL."""
    from ..business_review.verifications import effective_statuses
    return {idx: effective_statuses(doc, _loaded_verifications(doc))
            for idx, doc in enumerate(documents)}


def _field_state(fields: dict, verification: dict[str, str]) -> tuple[set[str], set[str]]:
    """一份单据的 (仍然阻塞门禁的字段, 不得判 PASS 的字段)。

    返回二元组是**既有契约**（业务审核线的 `test_field_verifications` 直接消费它），不要改形状。
    另需"已声明原件不存在"的字段时用 `_terminal_fields()`。
    """
    from ..parsing.current import current_parsing
    parsing = current_parsing(fields)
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
        from ..business_review.verifications import effective_rule_projection
        fields = dict(fields)
        projection = effective_rule_projection(d)
        fields["_rule_fields"] = projection
        for rule_field, entry in projection.items():
            if not isinstance(entry, dict):
                continue
            status = entry.get("status")
            if entry.get("source_field_keys") and "value" in entry:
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
            "；业务规则已照跑；未核实字段仅作提示与诊断列出，不再据此把相关规则判为未核验。",
        suggestion="先核实识别问题或补充原件；未核实金额不得当作0，也不得据此判通过。",
    )


def _facility_applicability(issues: list) -> RuleResult:
    return RuleResult(
        "FACILITY_APPLICABILITY", "本次提款与授信关联待核实", "A", Status.WARN,
        why="；".join(str(i.get("message")) for i in issues if isinstance(i, dict)),
        suggestion="对照提款指令及FOL核实主体、授信品种、组额度和币种；"
                   "不能使用集团总额度或静态限额推定可用余额。",
    )


def preload_verifications(task) -> None:
    """在 `run_all` 之前随对象预加载人工核实层；规则计算本身不触发数据库查询。

    拿不到 `db` 的调用点（`rule_orchestrator.run_rules`）用 `task` 反查会话后自足预加载，避免 `run_all` 因关系
    处于 unloaded 而**静默当作"无核实记录"**；无 DB 会话（纯对象 / SimpleNamespace）时静默跳过。
    """
    try:
        from sqlalchemy.orm import object_session
        session = object_session(task)
    except Exception:
        return
    if session is None:
        return
    from ..business_review.service import eager_load_verifications
    eager_load_verifications(session, task)

# 旧降级实现 `_unverified_result`（会把判定改写成 WARN）已随 2026-10-26 共识移除。


def disabled_rule_result(rule):
    """A disabled check has no calculation, verdict or fabricated evidence."""
    return RuleResult(rule.id, rule.name, rule.dimension, Status.SKIP,
        why='本版本规则已停用，本项未执行规则计算或AI审核，不代表通过。',
        rule_no=getattr(rule, 'rule_no', 0), sub_no=getattr(rule, 'sub_no', 0))


def run_all(documents: list, *, rule_snapshot=None) -> list[RuleResult]:
    """按注册顺序执行所有规则，返回结果列表（SKIP 的也保留以便排查）。"""
    if rule_snapshot is not None and rule_snapshot.get('rule_set_id','disbursement') != 'disbursement':
        from .declarative import run_declarative
        return run_declarative(documents,rule_snapshot)
    from ..parsing.current import current_parsing
    verification = _verification_latest(documents)
    pending: list[str] = []
    trackers: dict[int, _DocTracker] = {}
    without_receipt = 0
    document_errors = False
    for idx, d in enumerate(documents):
        fields = d.fields or {}
        parsing = current_parsing(fields)
        document_errors = document_errors or bool(parsing.get('document_errors'))
        if _NO_RECEIPT_MARKER in (parsing.get("document_errors") or []):
            without_receipt += 1
        doc_code = getattr(d, "doc_code", None) or "未命名单据"
        blocking, no_pass = _field_state(fields, verification.get(idx, {}))
        from ..business_review.verifications import field_decisions
        adopted = {key for key, decision in field_decisions(d).items() if decision.get("auto_adopted")}
        blocking -= adopted
        no_pass -= adopted
        trackers[idx] = _DocTracker(doc_code, no_pass, _terminal_fields(verification.get(idx, {})))
        if blocking or parsing.get("document_errors"):
            pending.append(doc_code)

    # Missing receipts are diagnostics; all independent rules still execute.

    results: list[RuleResult] = []
    if pending:
        diagnostic = _parsing_ready(pending)
        diagnostic.field_verification_only = not document_errors
        results.append(diagnostic)

    # 授信关联（门禁②）：不再整体早退，未 ready 时降为一条 WARN，规则照跑；
    # 且 FOL 的字段按不得判 PASS 处理，使"依赖授信关联结果的规则"落到 WARN。
    facility_context = None
    facility_candidates = [
        d for d in documents
        if "borrowers" in (current_parsing(d.fields).get("fields") or {})
    ]
    if facility_candidates:
        from ..parsing.facility import analyze_facility, saved_selection
        from ..business_review.verifications import facility_dtos
        stored = [current_parsing(d.fields).get("facility_context") for d in documents]
        stored = [c for c in stored if c]
        try:
            context = analyze_facility(
                facility_dtos(documents), saved_selection(documents),
                stored[0].get("task_request") if stored else None,
            )
        except ValueError:
            context = {"status": "needs_review",
                       "issues": [{"message": "授信关联候选已变化，请重新核对并确认。"}]}
        if context.get("status") != "ready":
            results.append(_facility_applicability(context.get("issues") or []))
            for idx, d in enumerate(documents):
                fields = d.fields or {}
                if "borrowers" in (current_parsing(fields).get("fields") or {}):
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
        if rule_snapshot is not None and rule.id not in rule_snapshot.get('rules',{}):
            continue
        if rule.id in (rule_snapshot or {}).get('deleted_rules', {}):
            continue
        for tracker in trackers.values():
            tracker.reset()
        if ((rule_snapshot or {}).get('rules', {}).get(rule.id) or {}).get('enabled') is False:
            results.append(disabled_rule_result(rule))
            continue
        try:
            result = rule.evaluate(bundle)
        except Exception as exc:
            # A local calculation failure is not a business violation and must
            # not prevent AI review or the remaining independent calculations.
            result = RuleResult(rule.id, rule.name, rule.dimension, Status.WARN,
                why=f"确定性计算未完成（{type(exc).__name__}）；交由AI结合原件继续初判",
                suggestion="结合原件核对本项；无法判断时说明具体缺口。",
                detail=[["计算执行异常", type(exc).__name__, "warn"]])
        # Supplement the workbook's declared types with actual deterministic
        # reads. Never infer AI dependencies from visible evidence links alone.
        result.dependency_document_types = sorted({
            _status_text(documents[idx].type_code)
            for idx, tracker in trackers.items() if tracker.whole or tracker.seen})
        # 回填规则序号与明细序号（规则类声明的元数据）
        result.rule_no = getattr(rule, "rule_no", 0)
        result.sub_no = getattr(rule, "sub_no", 0)
        # 质量与核实状态随 C1 传递；不因字段未核实覆盖确定性规则结果。
        results.append(result)
    if rule_snapshot is not None:
        from .declarative import run_declarative
        results.extend(run_declarative(documents,rule_snapshot))
    return results


def summarize(results: list[RuleResult]) -> dict:
    counts = {"pass": 0, "fail": 0, "warn": 0, "skip": 0}
    for r in results:
        counts[r.status.value] += 1
    return counts
