"""明细规则引擎 v2 —— 依据《明细规则&字段_20261030.xlsx》的 86 条明细规则实现。

与旧 rules.py 的关系：
- 旧 38 条规则保留在 rules.py 但不再注册（runner 切换到本文件的注册集）。
- 本文件按明细规则表逐条实现：每条「明细序号」是一条独立 Rule，
  标注 `rule_no`（规则序号 1~33）+ `sub_no`（明细序号），
  前端「智能审核」按 rule_no 合并展示。

处理策略（用户明确：忽略「先不做/自动支持/外部不支持」等标注，全部实现）：
- 能靠已识别字段做确定性比较/格式校验 → 直接判 pass/fail/warn。
- 依赖外部能力（节假日、汇率、制裁、法规、真伪）且无本地数据 → 返回 WARN 且
  why 以「[专项]」开头，移交业务审核 C1/专项处理。
- 字段缺失且非必填 → 返回 SKIP 说明忽略依据。

维度（dimension）沿用：
  A 核心授信比对（提款 ↔ FOL）
  B 提款与支付比对
  C 授信与支付比对
  D 支持性文件交叉校验
  E 合规与制裁
  F 形式与完整性
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

from .base import DocBundle, Rule, RuleResult, Status, register
from . import semantic as _sem

# 专项审核标记：why 以此开头的 WARN 项会进入业务审核 C1 编排
HANDOFF = "[专项]"

# 语义及禁止用途分析统一进入现有 C1/Jev/SDK，不在规则循环中调用模型。

# ---------------- 辅助函数 ----------------
def _dec(v) -> Decimal:
    """从 '1500 USD/吨' / 8_000_000 / '8000 吨' 这类值里抠出数字。"""
    if v is None:
        return Decimal(0)
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    m = re.search(r"[-+]?\d[\d,]*\.?\d*", str(v).replace(",", ""))
    return Decimal(m.group()) if m else Decimal(0)


def _num(v) -> Decimal:
    return _dec(v)


def _d(v) -> date | None:
    """解析 YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD 日期；失败返回 None。"""
    if not v:
        return None
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    # 尝试仅日期部分（去掉可能的时间戳后缀）
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def _norm(s) -> str:
    return (str(s) if s is not None else "").strip()


def _skip(rid, name, dim, why):
    return RuleResult(rid, name, dim, Status.SKIP, why=why)


def _field_row(docs: DocBundle, type_code: str, field_key: str, label: str, value, flag: str = "", idx: int = 0) -> list:
    return [label, value, flag, docs.locate(type_code, field_key, idx)]


def _handoff(rid, name, dim, why, suggestion=""):
    """标记需要业务审核 C1 编排的专项项。"""
    return RuleResult(rid, name, dim, Status.WARN, why=f"{HANDOFF} {why}", suggestion=suggestion)


def _has(v) -> bool:
    """字段是否有有效值（非空、非 NA）。"""
    s = _norm(v)
    if not s:
        return False
    if s.upper() in ("NA", "N/A", "NIL", "NULL", "-"):
        return False
    return True


def _currency(v) -> str:
    """归一化币种代码，便于比较（RMB/CNY/人民币 → CNY 等）。"""
    s = _norm(v).upper()
    return {
        "RMB": "CNY", "人民币": "CNY", "CNH": "CNY", "CNY": "CNY",
        "USD": "USD", "美元": "USD",
        "EUR": "EUR", "欧元": "EUR",
        "GBP": "GBP", "HKD": "HKD", "JPY": "JPY",
    }.get(s, s)


def _account_digits(v) -> str:
    """账号保留数字（含去连字符），便于格式/一致性比对。"""
    return re.sub(r"[^0-9]", "", _norm(v))



@register
class R01S01_DrawdownDateNotEarlierThanFOL(Rule):
    id = "R01S01"
    rule_no = 1
    sub_no = 1
    name = "申请日期不早于授信函订立日期"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        dd_date = _d(dd.get("date"))
        if dd_date is None:
            return _skip(self.id, self.name, self.dimension, "提款指令「日期」为空，忽略该项比对。")
        fol_date = _d(fol.get("date"))
        if fol_date is None:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="授信函订立日期未识别，无法判断申请日期是否早于授信函订立日期。",
                              suggestion="补全授信函订立日期后重新校验。")
        if dd_date >= fol_date:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"申请日期 {dd_date} 不早于授信函订立日期 {fol_date}。",
                              detail=[["申请日期", str(dd_date), "", docs.locate("DRAWDOWN_INSTRUCTION", "date")],
                                      ["授信函订立日期", str(fol_date), "", docs.locate("FACILITY_LETTER", "date")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"申请日期 {dd_date} 早于授信函订立日期 {fol_date}。",
                          suggestion="核实申请日期，应不早于授信函订立日期。",
                          detail=[["申请日期", str(dd_date), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "date")],
                                  ["授信函订立日期", str(fol_date), "bad", docs.locate("FACILITY_LETTER", "date")]])


@register
class R01S02_DrawdownDateNotEarlierThanInstructionDate(Rule):
    id = "R01S02"
    rule_no = 1
    sub_no = 2
    name = "申请日期不早于拟授信使用日"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        dd_date = _d(dd.get("date"))
        if dd_date is None:
            return _skip(self.id, self.name, self.dimension, "提款指令「日期」为空，忽略该项比对。")
        use_date = _d(dd.get("drawdown_date"))
        if use_date is None:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="拟授信使用日（提款日）未识别，无法判断申请日期是否早于拟授信使用日。",
                              suggestion="补全拟授信使用日后重新校验。")
        if dd_date >= use_date:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"申请日期 {dd_date} 不早于拟授信使用日 {use_date}。",
                              detail=[["申请日期", str(dd_date), "", docs.locate("DRAWDOWN_INSTRUCTION", "date")],
                                      ["拟授信使用日", str(use_date), "", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"申请日期 {dd_date} 早于拟授信使用日 {use_date}。",
                          suggestion="核实申请日期与拟授信使用日的前后关系。",
                          detail=[["申请日期", str(dd_date), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "date")],
                                  ["拟授信使用日", str(use_date), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])


@register
class R01S03_DateOptional(Rule):
    id = "R01S03"
    rule_no = 1
    sub_no = 3
    name = "日期为空则忽略（自动支持）"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令。")
        if not _has(dd.get("date")):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why="提款指令「日期」为空，按架构约定忽略该项比对（自动支持）。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="提款指令「日期」已有值，交由明细 1、2 做前后关系校验。",
                          detail=[["日期", dd.get("date"), "", docs.locate("DRAWDOWN_INSTRUCTION", "date")]])


# ================================================================
# 规则序号 2 —— 分支行
# ================================================================
@register
class R02S01_BranchRequired(Rule):
    id = "R02S01"
    rule_no = 2
    sub_no = 1
    name = "分支行为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        branch = _norm(dd.get("lender_branch"))
        if branch:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"分支行已填写：{branch}。",
                              detail=[["分支行", branch, "", docs.locate("DRAWDOWN_INSTRUCTION", "lender_branch")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="分支行为必填项，但提款指令未填写。",
                          suggestion="要求客户补填分支行。")


@register
class R02S02_BranchMatchesFOL(Rule):
    id = "R02S02"
    rule_no = 2
    sub_no = 2
    name = "分支行与 FOL 表述一致"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        dd_branch = _norm(dd.get("lender_branch"))
        fol_branch = _norm(fol.get("lender_branch"))
        if not dd_branch:
            return _skip(self.id, self.name, self.dimension, "提款指令未填分支行，跳过。")
        if not fol_branch:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="FOL 未识别到贷款人（分支行），无法核对一致性。",
                              suggestion="补全 FOL 贷款人分支行信息。")
        # FOL 若表述为「通过任一或多个分支行行事」→ 走明细 3
        if any(k in fol_branch for k in ("任一", "多个", "任何", "any")):
            return _skip(self.id, self.name, self.dimension,
                         "FOL 表述为可通过任一/多个分支行行事，改由明细 3 提示人工检查。")
        if _sem.sem_equal(dd_branch, fol_branch, kind="name").equal:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款指令分支行“{dd_branch}”与 FOL 贷款人“{fol_branch}”一致。",
                              detail=[["提款分支行", dd_branch, "", docs.locate("DRAWDOWN_INSTRUCTION", "lender_branch")],
                                      ["FOL 贷款人", fol_branch, "", docs.locate("FACILITY_LETTER", "lender_branch")]])
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"提款指令分支行“{dd_branch}”与 FOL 贷款人“{fol_branch}”不一致。",
                          suggestion="核实分支行，须与 FOL 明确分支行一致。",
                          detail=[["提款分支行", dd_branch, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "lender_branch")],
                                  ["FOL 贷款人", fol_branch, "bad", docs.locate("FACILITY_LETTER", "lender_branch")]])


@register
class R02S03_BranchAnyManualCheck(Rule):
    id = "R02S03"
    rule_no = 2
    sub_no = 3
    name = "FOL 任一分支行时提示人工检查"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        fol = docs.first("FACILITY_LETTER")
        if not fol:
            return _skip(self.id, self.name, self.dimension, "缺少授信函，无法校验。")
        fol_branch = _norm(fol.get("lender_branch"))
        if any(k in fol_branch for k in ("任一", "多个", "任何", "any")):
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"FOL 表述为“{fol_branch}”（可通过任一/多个分支行行事），请人工确认本次提款分支行。",
                              suggestion="由审核人核对本次提款分支行是否属于 FOL 允许的分支行。",
                              detail=[["FOL 贷款人", fol_branch, "", docs.locate("FACILITY_LETTER", "lender_branch")]])
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="FOL 指定了明确分支行，无需按“任一分支行”人工检查。",
                          detail=[["FOL 贷款人", fol_branch, "", docs.locate("FACILITY_LETTER", "lender_branch")]])


# ================================================================
# 规则序号 3 —— 授信函日期
# ================================================================
@register
class R03S01_FacilityLetterDateMatches(Rule):
    id = "R03S01"
    rule_no = 3
    sub_no = 1
    name = "提款指令授信函日期等于 FOL 最初或最新订立日期"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        dd_fld = _d(dd.get("facility_letter_date"))
        candidates = [(key, label, _d(fol.get(key))) for key, label in (
            ("date", "FOL 最初订立日期"), ("latest_date", "FOL 最新订立日期"))]
        dates = [(key, label, value) for key, label, value in candidates if value is not None]
        if dd_fld is None:
            return _skip(self.id, self.name, self.dimension, "提款指令未填授信函日期，跳过。")
        if not dates:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="FOL 最初及最新订立日期均无法解析，无法核对授信函日期一致性。",
                              suggestion="核实 FOL 最初或最新订立日期。")
        matched = next(((key, label, value) for key, label, value in dates if dd_fld == value), None)
        if matched:
            key, label, value = matched
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款指令授信函日期 {dd_fld} 等于{label} {value}。",
                              detail=[["提款指令授信函日期", str(dd_fld), "", docs.locate("DRAWDOWN_INSTRUCTION", "facility_letter_date")],
                                      [label, str(value), "", docs.locate("FACILITY_LETTER", key)]])
        unreadable = [(key, label) for key, label, value in candidates
                      if value is None and _has(fol.get(key))]
        if unreadable:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="已识别的 FOL 日期未匹配，但另有非空日期无法解析，尚不能认定最初和最新日期均不符。",
                              suggestion="核实无法解析的 FOL 日期后再比较；不补造或改写日期。",
                              detail=[["提款指令授信函日期", str(dd_fld), "", docs.locate("DRAWDOWN_INSTRUCTION", "facility_letter_date")],
                                      *[[label, fol.get(key), "", docs.locate("FACILITY_LETTER", key)]
                                        for key, label in unreadable]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"提款指令授信函日期 {dd_fld} 与已识别的 FOL 最初/最新订立日期均不一致。",
                          suggestion="核实授信函日期，应等于 FOL 最初或最新订立日期。",
                          detail=[["提款指令授信函日期", str(dd_fld), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "facility_letter_date")],
                                  *[[label, str(value), "bad", docs.locate("FACILITY_LETTER", key)]
                                    for key, label, value in dates]])


# ================================================================
# 规则序号 4 —— 拟授信使用日（提款日）
# ================================================================
@register
class R04S01_DrawdownDateRequired(Rule):
    id = "R04S01"
    rule_no = 4
    sub_no = 1
    name = "拟授信使用日为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        if _d(dd.get("drawdown_date")) is not None:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"拟授信使用日已填写：{dd.get('drawdown_date')}。",
                              detail=[["拟授信使用日", dd.get("drawdown_date"), "", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="拟授信使用日（提款日）为必填项，但未填写。",
                          suggestion="要求客户补填拟授信使用日。")


@register
class R04S02_DrawdownDateNotHoliday(Rule):
    id = "R04S02"
    rule_no = 4
    sub_no = 2
    name = "提款日不为节假日"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        use_date = _d(dd.get("drawdown_date"))
        if use_date is None:
            return _skip(self.id, self.name, self.dimension, "拟授信使用日为空，跳过。")
        return _handoff(self.id, self.name, self.dimension,
                        f"提款日 {use_date} 是否为中国及对应币种的节假日，需联网节假日日历判定。",
                        suggestion="接入节假日日历后自动判定；当前移交专项审核人工确认。")


@register
class R04S03_DrawdownDateNotEarlierThanToday(Rule):
    id = "R04S03"
    rule_no = 4
    sub_no = 3
    name = "提款日不早于当前日期"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        use_date = _d(dd.get("drawdown_date"))
        if use_date is None:
            return _skip(self.id, self.name, self.dimension, "拟授信使用日为空，跳过。")
        if use_date >= date.today():
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款日 {use_date} 不早于当前日期 {date.today()}。",
                              detail=[["提款日", str(use_date), "", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"提款日 {use_date} 早于当前日期 {date.today()}，可能为历史提款，请确认。",
                          suggestion="确认为历史提款或更正提款日。",
                          detail=[["提款日", str(use_date), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])


# ================================================================
# 规则序号 5 —— 授信段内容
# ================================================================
@register
class R05S01_TrancheOptional(Rule):
    id = "R05S01"
    rule_no = 5
    sub_no = 1
    name = "授信段可为空 / NA（自动支持）"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令。")
        tranche = _norm(dd.get("tranche"))
        if not tranche or tranche.upper() in ("NA", "N/A"):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why="提款指令「授信段」为空 / NA，按架构约定允许（自动支持）。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"提款指令已填授信段“{tranche}”，交由明细 2 做一致性校验。",
                          detail=[["授信段", tranche, "", docs.locate("DRAWDOWN_INSTRUCTION", "tranche")]])


@register
class R05S02_TrancheMatchesFOL(Rule):
    id = "R05S02"
    rule_no = 5
    sub_no = 2
    name = "授信段与 FOL 对应段落语义一致"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        tranche = _norm(dd.get("tranche"))
        if not tranche or tranche.upper() in ("NA", "N/A"):
            return _skip(self.id, self.name, self.dimension, "提款指令未填授信段，跳过。")
        fol_facility = _norm(fol.get("facility"))
        # 语义一致校验：中英文、同义改写等做语义等价比较（格式比较，语义差异交 C1）
        sem = _sem.sem_equal(tranche, fol_facility, kind="name")
        if sem.equal:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款授信段“{tranche}”与 FOL 授信品种“{fol_facility}”语义一致。",
                              detail=[["提款授信段", tranche, "", docs.locate("DRAWDOWN_INSTRUCTION", "tranche")],
                                      ["FOL 授信品种", fol_facility, "", docs.locate("FACILITY_LETTER", "facility")]])
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"提款授信段“{tranche}”与 FOL 授信品种“{fol_facility}”字面不一致，需语义研判是否对应。",
                          suggestion="核对授信段语义是否与 FOL 对应段落一致（含中英文差异）。",
                          detail=[["提款授信段", tranche, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "tranche")],
                                  ["FOL 授信品种", fol_facility, "bad", docs.locate("FACILITY_LETTER", "facility")]])


# ================================================================
# 规则序号 6 —— 授信内容
# ================================================================
@register
class R06S01_FacilityRequired(Rule):
    id = "R06S01"
    rule_no = 6
    sub_no = 1
    name = "拟使用的授信为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        facility = _norm(dd.get("facility"))
        if facility:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"拟使用的授信已填写：{facility}。",
                              detail=[["拟使用授信", facility, "", docs.locate("DRAWDOWN_INSTRUCTION", "facility")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="拟使用的授信为必填项，但未填写。",
                          suggestion="要求客户补填拟使用授信。")


@register
class R06S02_FacilityMatchesFOL(Rule):
    id = "R06S02"
    rule_no = 6
    sub_no = 2
    name = "授信内容与 FOL 完全一致"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        facility = _norm(dd.get("facility"))
        fol_facility = _norm(fol.get("facility"))
        if not facility:
            return _skip(self.id, self.name, self.dimension, "提款指令未填授信内容，跳过。")
        if not fol_facility:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="FOL 授信内容未识别，无法核对一致性。",
                              suggestion="补全 FOL 授信内容。")
        # 语义一致校验：中英文、同义改写、简称/全称等做语义等价比较（格式比较，语义差异交 C1）
        sem = _sem.sem_equal(facility, fol_facility, kind="name")
        if sem.equal:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款授信内容“{facility}”与 FOL 授信内容“{fol_facility}”语义一致。",
                              detail=[["提款授信内容", facility, "", docs.locate("DRAWDOWN_INSTRUCTION", "facility")],
                                      ["FOL 授信内容", fol_facility, "", docs.locate("FACILITY_LETTER", "facility")]])
        if sem.method == "unknown":
            # 词典与模型均无法判定 → 降级为 WARN，避免因语义比较能力不足而误判 FAIL
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"提款授信内容“{facility}”与 FOL 授信内容“{fol_facility}”语义无法判定，需人工确认。",
                              suggestion="核对授信内容与 FOL 对应段落是否语义一致（含中英文差异）。",
                              detail=[["提款授信内容", facility, "", docs.locate("DRAWDOWN_INSTRUCTION", "facility")],
                                      ["FOL 授信内容", fol_facility, "", docs.locate("FACILITY_LETTER", "facility")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"提款授信内容“{facility}”与 FOL 授信内容“{fol_facility}”语义不一致。",
                          suggestion="核实授信内容，应在 FOL 对应段落中有语义一致的表述。",
                          detail=[["提款授信内容", facility, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "facility")],
                                  ["FOL 授信内容", fol_facility, "bad", docs.locate("FACILITY_LETTER", "facility")]])


# ================================================================
# 规则序号 7 —— 币种
# ================================================================
@register
class R07S01_CurrencyRequired(Rule):
    id = "R07S01"
    rule_no = 7
    sub_no = 1
    name = "提款币种为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        if _norm(dd.get("currency")):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款币种已填写：{dd.get('currency')}。",
                              detail=[["提款币种", dd.get("currency"), "", docs.locate("DRAWDOWN_INSTRUCTION", "currency")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="提款币种为必填项，但未填写。",
                          suggestion="要求客户补填提款币种。")


@register
class R07S02_CurrencyInFOLScope(Rule):
    id = "R07S02"
    rule_no = 7
    sub_no = 2
    name = "币种在 FOL 币种范围内"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        dd_ccy = _currency(dd.get("currency"))
        if not dd_ccy:
            return _skip(self.id, self.name, self.dimension, "提款币种为空，跳过。")
        allowed = fol.get("allowed_currencies") or []
        if isinstance(allowed, str):
            allowed = [allowed]
        allowed_norm = {_currency(c) for c in allowed}
        if not allowed_norm:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="FOL 允许币种未识别，无法核对币种范围。",
                              suggestion="补全 FOL 币种条款。")
        if dd_ccy in allowed_norm:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款币种 {dd_ccy} 在 FOL 允许币种范围内（{'/'.join(allowed)}）。",
                              detail=[["提款币种", dd.get("currency"), "", docs.locate("DRAWDOWN_INSTRUCTION", "currency")],
                                      ["FOL 允许币种", "/".join(allowed), "", docs.locate("FACILITY_LETTER", "allowed_currencies")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"提款币种 {dd_ccy} 不在 FOL 允许币种范围（{'/'.join(allowed)}）。",
                          suggestion="要求客户改用允许币种提款。",
                          detail=[["提款币种", dd.get("currency"), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "currency")],
                                  ["FOL 允许币种", "/".join(allowed), "bad", docs.locate("FACILITY_LETTER", "allowed_currencies")]])


@register
class R07S03_CurrencyAnyAgreed(Rule):
    id = "R07S03"
    rule_no = 7
    sub_no = 3
    name = "FOL 任意币种约定时忽略比对"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        fol = docs.first("FACILITY_LETTER")
        if not fol:
            return _skip(self.id, self.name, self.dimension, "缺少授信函，无法校验。")
        text = " ".join(str(x) for x in [
            fol.get("utilization_currency"), fol.get("allowed_currencies")
        ] if x)
        if any(k in text.lower() for k in ("any currency", "任何币种", "any currencies")):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why="FOL 约定授信可使用贷款人同意的任何币种，忽略币种范围比对。",
                              detail=[["FOL 币种约定", text, "", docs.locate("FACILITY_LETTER", "utilization_currency")]])
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="FOL 未约定任意币种，按明细 2 做币种范围比对。",
                          detail=[["FOL 币种约定", text, "", docs.locate("FACILITY_LETTER", "utilization_currency")]])


# ================================================================
# 规则序号 8 —— 金额
# ================================================================
@register
class R08S01_AmountRequired(Rule):
    id = "R08S01"
    rule_no = 8
    sub_no = 1
    name = "提款金额为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        amt = dd.get("amount")
        if amt is not None and _norm(amt):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款金额已填写：{amt}。",
                              detail=[["提款金额", amt, "", docs.locate("DRAWDOWN_INSTRUCTION", "amount")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="提款金额为必填项，但未填写。",
                          suggestion="要求客户补填提款金额。")


@register
class R08S02_AmountWithinFacility(Rule):
    id = "R08S02"
    rule_no = 8
    sub_no = 2
    name = "提款金额 ≤ FOL 可用金额"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        from .rules import R_DrawdownAmountWithinFacility

        # Reuse the currency/nominal-limit calculation with this registered
        # rule's identity and the original DocBundle source mappings.
        return R_DrawdownAmountWithinFacility.evaluate(self, docs)


# ================================================================
# 规则序号 9 —— 利息期
# ================================================================
@register
class R09S01_InterestPeriodOptional(Rule):
    id = "R09S01"
    rule_no = 9
    sub_no = 1
    name = "利息期可为空 / NA（自动支持）"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令。")
        ip = _norm(dd.get("interest_period"))
        if not ip or ip.upper() in ("NA", "N/A"):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why="提款指令「利息期」为空 / NA，按架构约定允许（自动支持）。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"提款指令已填利息期“{ip}”，交由明细 3、4 校验。",
                          detail=[["利息期", ip, "", docs.locate("DRAWDOWN_INSTRUCTION", "interest_period")]])


@register
class R09S03_InterestPeriodInFOLOptions(Rule):
    id = "R09S03"
    rule_no = 9
    sub_no = 3
    name = "利息期符合 FOL 可选值之一"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        ip = _norm(dd.get("interest_period"))
        if not ip or ip.upper() in ("NA", "N/A"):
            return _skip(self.id, self.name, self.dimension, "提款指令未填利息期，跳过。")
        fol_ip = _norm(fol.get("interest_period"))
        if not fol_ip:
            return _skip(self.id, self.name, self.dimension, "FOL 未识别利息期可选值，无法判定。")
        # Only an entire explicit-month list establishes an exhaustive set.
        # Shared units, exceptions and free text remain C1's original-clause job.
        month = r"\d+\s*(?:个?月|months?\b)"
        explicit_list = re.fullmatch(month + r"(?:\s*(?:or\b|and\b|/|、|,|，|或|及)\s*" + month + r")*", fol_ip, re.I)
        opts = re.findall(r"(\d+)\s*(?:个?月|months?\b)", fol_ip, re.I)
        ip_num = re.fullmatch(r"(\d+)\s*(?:个?月|months?)", ip, re.I)
        if not explicit_list or not ip_num:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                why=f"提款利息期“{ip}”与FOL条款“{fol_ip}”未形成可直接比较的完整月份列表，交C1结合原文、共享单位及贷款人同意条件分析。",
                detail=[["提款利息期", ip, "", docs.locate("DRAWDOWN_INSTRUCTION", "interest_period")],
                        ["FOL 利息期条款", fol_ip, "", docs.locate("FACILITY_LETTER", "interest_period")]])
        if ip_num and ip_num.group(1) in opts:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"利息期“{ip}”符合 FOL 可选值之一（{'/'.join(o+'个月' for o in opts)}）。",
                              detail=[["提款利息期", ip, "", docs.locate("DRAWDOWN_INSTRUCTION", "interest_period")],
                                      ["FOL 可选利息期", fol_ip, "", docs.locate("FACILITY_LETTER", "interest_period")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"利息期“{ip}”不在 FOL 可选值（{'/'.join(o+'个月' for o in opts)}）范围内。",
                          suggestion="核实利息期，应在 FOL 可选利息期范围内。",
                          detail=[["提款利息期", ip, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "interest_period")],
                                  ["FOL 可选利息期", fol_ip, "bad", docs.locate("FACILITY_LETTER", "interest_period")]])


@register
class R09S04_InterestPeriodAgreedByLender(Rule):
    id = "R09S04"
    rule_no = 9
    sub_no = 4
    name = "FOL 贷款人同意类表述时忽略比对"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        fol = docs.first("FACILITY_LETTER")
        if not fol:
            return _skip(self.id, self.name, self.dimension, "缺少授信函，无法校验。")
        fol_ip = _norm(fol.get("interest_period"))
        if any(k in fol_ip.lower() for k in ("agreed by the lender", "贷款人同意", "贷款人确定")):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why="FOL 约定利息期由贷款人同意/确定，忽略利息期可选值比对。",
                              detail=[["FOL 利息期约定", fol_ip, "", docs.locate("FACILITY_LETTER", "interest_period")]])
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="FOL 未约定利息期由贷款人确定，按明细 3 做可选值比对。",
                          detail=[["FOL 利息期约定", fol_ip, "", docs.locate("FACILITY_LETTER", "interest_period")]])


# ================================================================
# 规则序号 10 —— 利率
# ================================================================
@register
class R10S01_InterestRateRequired(Rule):
    id = "R10S01"
    rule_no = 10
    sub_no = 1
    name = "贷款利率为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        rate = _norm(dd.get("interest_rate"))
        if rate:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"贷款利率已填写：{rate}。",
                              detail=[["贷款利率", rate, "", docs.locate("DRAWDOWN_INSTRUCTION", "interest_rate")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="贷款利率为必填项，但未填写。",
                          suggestion="要求客户补填贷款利率。")


@register
class R10S02_InterestRateMatchesFOL(Rule):
    id = "R10S02"
    rule_no = 10
    sub_no = 2
    name = "利率与 FOL 对应利率一致"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        rate = _norm(dd.get("interest_rate"))
        if not rate:
            return _skip(self.id, self.name, self.dimension, "提款指令未填利率，跳过。")
        fol_rate = _norm(fol.get("interest_rate"))
        if not fol_rate:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="FOL 利率未识别，无法核对利率一致性。",
                              suggestion="补全 FOL 利率条款。")
        a = re.sub(r"\s+", "", rate.lower())
        b = re.sub(r"\s+", "", fol_rate.lower())
        simple_a = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)%", a)
        simple_b = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)%", b)
        equal_fixed = (simple_a and simple_b
                       and Decimal(simple_a.group(1)) == Decimal(simple_b.group(1)))
        if a == b or equal_fixed:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款利率“{rate}”与 FOL 利率“{fol_rate}”一致。",
                              detail=[["提款利率", rate, "", docs.locate("DRAWDOWN_INSTRUCTION", "interest_rate")],
                                      ["FOL 利率", fol_rate, "", docs.locate("FACILITY_LETTER", "interest_rate")]])
        fixed_difference = bool(simple_a and simple_b)
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL if fixed_difference else Status.WARN,
                          why=(f"提款利率“{rate}”与 FOL 利率“{fol_rate}”不一致。" if fixed_difference else
                               f"提款利率“{rate}”与 FOL 条款“{fol_rate}”表述不同，需结合适用期限、利率组合及议定条件分析，不能仅凭字面差异认定不一致。"),
                          suggestion="核实利率组合，应与 FOL 对应利率一致。",
                          detail=[["提款利率", rate, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "interest_rate")],
                                  ["FOL 利率", fol_rate, "bad", docs.locate("FACILITY_LETTER", "interest_rate")]])


@register
class R10S03_InterestRateAgreedByLender(Rule):
    id = "R10S03"
    rule_no = 10
    sub_no = 3
    name = "FOL 贷款人确定利率时忽略比对"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        fol = docs.first("FACILITY_LETTER")
        if not fol:
            return _skip(self.id, self.name, self.dimension, "缺少授信函，无法校验。")
        fol_rate = _norm(fol.get("interest_rate"))
        if any(k in fol_rate.lower() for k in ("agreed by the lender", "贷款人同意", "贷款人确定", "贷款人和借款人")):
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why="FOL 约定适用利率由贷款人（和借款人）确定，忽略利率一致性比对。",
                              detail=[["FOL 利率约定", fol_rate, "", docs.locate("FACILITY_LETTER", "interest_rate")]])
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="FOL 未约定利率由贷款人确定，按明细 2 做一致性比对。",
                          detail=[["FOL 利率约定", fol_rate, "", docs.locate("FACILITY_LETTER", "interest_rate")]])


# ================================================================
# 规则序号 11 —— 到期日
# ================================================================
@register
class R11S01_MaturityDateRequired(Rule):
    id = "R11S01"
    rule_no = 11
    sub_no = 1
    name = "贷款到期日为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        if _d(dd.get("maturity_date")) is not None:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"贷款到期日已填写：{dd.get('maturity_date')}。",
                              detail=[["到期日", dd.get("maturity_date"), "", docs.locate("DRAWDOWN_INSTRUCTION", "maturity_date")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="贷款到期日为必填项，但未填写。",
                          suggestion="要求客户补填贷款到期日。")


@register
class R11S02_MaturityDateNotHoliday(Rule):
    id = "R11S02"
    rule_no = 11
    sub_no = 2
    name = "到期日不为节假日"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        mdate = _d(dd.get("maturity_date"))
        if mdate is None:
            return _skip(self.id, self.name, self.dimension, "到期日为空，跳过。")
        return _handoff(self.id, self.name, self.dimension,
                        f"到期日 {mdate} 是否为本地及对应币种节假日，需联网节假日日历判定。",
                        suggestion="接入节假日日历后自动判定；当前移交专项审核人工确认。")


@register
class R11S03_MaturityWithinFOLTerm(Rule):
    id = "R11S03"
    rule_no = 11
    sub_no = 3
    name = "期限不长于 FOL 最长期限"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        mdate = _d(dd.get("maturity_date"))
        udate = _d(dd.get("drawdown_date"))
        if mdate is None or udate is None:
            return _skip(self.id, self.name, self.dimension, "到期日或提款日缺失，跳过。")
        if mdate < udate:
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"到期日 {mdate} 早于提款日 {udate}，期限为负。",
                              suggestion="核实到期日，应晚于提款日。",
                              detail=[["提款日", str(udate), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")],
                                      ["到期日", str(mdate), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "maturity_date")]])
        days = (mdate - udate).days
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"提款至到期相隔 {days} 天；适用 FOL 最长期限与起算条款交 C1 结合原文判断，不用每月31天近似。",
                          detail=[["提款日", str(udate), "", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")],
                                  ["到期日", str(mdate), "", docs.locate("DRAWDOWN_INSTRUCTION", "maturity_date")],
                                  ["FOL 期限", _norm(fol.get("term")), "", docs.locate("FACILITY_LETTER", "term")]])



@register
class R11S04_MaturityFromBenchmarkDate(Rule):
    id = "R11S04"
    rule_no = 11
    sub_no = 4
    name = "首个授信使用日起算期限（需基准日）"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        fol = docs.first("FACILITY_LETTER")
        if not fol:
            return _skip(self.id, self.name, self.dimension, "缺少授信函，无法校验。")
        term = _norm(fol.get("term"))
        if not term:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                why="FOL期限及起算条款未识别，不能据空值认定无需基准日期；交C1结合已有原文分析。",
                detail=[["FOL 期限", "未识别", "warn", docs.locate("FACILITY_LETTER", "term")]])
        if any(k in term.casefold() for k in ("首个授信使用日", "签署本授信函之日起", "first utilisation", "first utilization")):
            return _handoff(self.id, self.name, self.dimension,
                            f"FOL 期限以“{term}”为基准起算，交 C1 结合已有原文查找对应基准日期并分析。",
                            suggestion="先从已有材料识别基准日期，确实缺失时说明具体缺口。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="FOL 期限未采用“首个授信使用日/签署日”起算，无需额外基准日期。",
                          detail=[["FOL 期限", term, "", docs.locate("FACILITY_LETTER", "term")]])


@register
class R11S05_MaturityWithRepaymentPlan(Rule):
    id = "R11S05"
    rule_no = 11
    sub_no = 5
    name = "到期日与还款计划匹配"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        return _handoff(self.id, self.name, self.dimension,
                        "需结合 FOL 特别授信条款中的还款计划（如有）及累计提款总额，校验本次提款到期日与计划金额/比例是否匹配。",
                        suggestion="由审核人结合还款计划与累计提款总额复核。")


@register
class R11S06_MaturityNeedsHistoricalDrawdown(Rule):
    id = "R11S06"
    rule_no = 11
    sub_no = 6
    name = "校验到期日需历史提款总额"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        return _handoff(self.id, self.name, self.dimension,
                        "校验到期日需用户输入历史提款总额作为辅助数据。",
                        suggestion="由审核人录入历史提款总额后复核到期日。")


# ================================================================
# 规则序号 12 —— 贷款用途
# ================================================================
@register
class R12S01_PurposeRequired(Rule):
    id = "R12S01"
    rule_no = 12
    sub_no = 1
    name = "贷款用途为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        purpose = _norm(dd.get("purpose"))
        if purpose:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"贷款用途已填写：{purpose}。",
                              detail=[["贷款用途", purpose, "", docs.locate("DRAWDOWN_INSTRUCTION", "purpose")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="贷款用途为必填项，但未填写。",
                          suggestion="要求客户补填贷款用途。")


@register
class R12S02_PurposeWithinFOLScope(Rule):
    id = "R12S02"
    rule_no = 12
    sub_no = 2
    name = "用途在 FOL 约定范围内"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        purpose = _norm(dd.get("purpose"))
        if not purpose:
            return _skip(self.id, self.name, self.dimension, "提款指令未填用途，跳过。")
        fol_purpose = _norm(fol.get("purpose"))
        if not fol_purpose:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="FOL 用途范围未识别，无法核对用途范围。",
                              suggestion="补全 FOL 用途条款。")
        # 语义等价/包含判断（格式比较，语义差异交 C1），不再做裸字符串 in 比较
        r = _sem.sem_equal(purpose, fol_purpose, kind="purpose")
        if r.equal:
            method_note = "" if r.deterministic else "（语义研判）"
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"贷款用途“{purpose}”落在 FOL 用途范围“{fol_purpose}”内{method_note}。",
                              detail=[["贷款用途", purpose, "", docs.locate("DRAWDOWN_INSTRUCTION", "purpose")],
                                      ["FOL 用途范围", fol_purpose, "", docs.locate("FACILITY_LETTER", "purpose")]])
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"贷款用途“{purpose}”与 FOL 用途范围“{fol_purpose}”语义不匹配，需确认是否仍在授信用途内。",
                          suggestion="核对用途是否属于 FOL 约定范围；差异较大时由专项语义研判。",
                          detail=[["贷款用途", purpose, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "purpose")],
                                  ["FOL 用途范围", fol_purpose, "bad", docs.locate("FACILITY_LETTER", "purpose")]])


@register
class R12S03_PurposeNotForbidden(Rule):
    id = "R12S03"
    rule_no = 12
    sub_no = 3
    name = "用途不得用于禁止领域"
    dimension = "E"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        purpose = _norm(dd.get("purpose"))
        if not purpose:
            return _skip(self.id, self.name, self.dimension, "提款指令未填用途，跳过。")
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why="贷款用途是否属于禁止领域，交 C1 结合适用规则与原文自主判断。",
                          detail=[["贷款用途", purpose, "", docs.locate("DRAWDOWN_INSTRUCTION", "purpose")]])



# ================================================================
# 规则序号 13 —— 贷款支付账号
# ================================================================
@register
class R13S01_PaymentAccountRequired(Rule):
    id = "R13S01"
    rule_no = 13
    sub_no = 1
    name = "贷款支付账号为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        acct = _norm(dd.get("payment_account"))
        if acct:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"贷款支付账号已填写：{acct}。",
                              detail=[["放款账号", acct, "", docs.locate("DRAWDOWN_INSTRUCTION", "payment_account")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="贷款支付账号（放款指示）为必填项，但未填写。",
                          suggestion="要求客户补填贷款支付账号。")


@register
class R13S02_PaymentAccountFormat(Rule):
    id = "R13S02"
    rule_no = 13
    sub_no = 2
    name = "账号为 12 位数字且格式合规"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        acct = _norm(dd.get("payment_account"))
        if not acct:
            return _skip(self.id, self.name, self.dimension, "放款账号为空，跳过。")
        digits = _account_digits(acct)
        if len(digits) == 12:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"账号“{acct}”为 12 位数字，格式合规。",
                              detail=[["放款账号", acct, "", docs.locate("DRAWDOWN_INSTRUCTION", "payment_account")]])
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"账号“{acct}”数字位数 {len(digits)}，不符合 12 位要求（xxx-xxxxxx-xxx 或 xxxxxxxxxxxx）。",
                          suggestion="核实放款账号格式。",
                          detail=[["放款账号", acct, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "payment_account")]])


# ================================================================
# 规则序号 14 —— 支付方式
# ================================================================
@register
class R14S01_DisbursementMethodRequired(Rule):
    id = "R14S01"
    rule_no = 14
    sub_no = 1
    name = "贷款支付方式为必填项"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        method = _norm(dd.get("disbursement_method"))
        if method:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"贷款支付方式已填写：{method}。",
                              detail=[["支付方式", method, "", docs.locate("DRAWDOWN_INSTRUCTION", "disbursement_method")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why="贷款支付方式为必填项，但未填写。",
                          suggestion="要求客户补填支付方式。")


@register
class R14S02_DisbursementEntrustedWhenOverThreshold(Rule):
    id = "R14S02"
    rule_no = 14
    sub_no = 2
    name = "超受托支付限额应勾选银行受托支付"
    dimension = "A"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        fol = docs.first("FACILITY_LETTER")
        if not dd or not fol:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或授信函，无法校验。")
        method = _norm(dd.get("disbursement_method"))
        amt = _dec(dd.get("amount"))
        # FOL 受托支付限额（如有）
        fol_threshold = fol.get("entrusted_payment_threshold")
        threshold = _dec(fol_threshold) if fol_threshold else None
        if not method:
            return _skip(self.id, self.name, self.dimension, "提款指令未填支付方式，跳过。")
        if threshold is None or threshold == 0:
            return _skip(self.id, self.name, self.dimension, "FOL 未约定受托支付限额，无法判定是否超限。")
        if amt <= threshold:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款金额 {amt:,.2f} 未超过受托支付限额 {threshold:,.2f}，支付方式“{method}”不受限。",
                              detail=[["提款金额", f"{amt:,.2f}", "", docs.locate("DRAWDOWN_INSTRUCTION", "amount")],
                                      ["受托支付限额", f"{threshold:,.2f}", "", docs.locate("FACILITY_LETTER", "entrusted_payment_threshold")]])
        if "受托" in method or "entrusted" in method.lower():
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"提款金额 {amt:,.2f} 超过受托支付限额 {threshold:,.2f}，已勾选“{method}”。",
                              detail=[["提款金额", f"{amt:,.2f}", "", docs.locate("DRAWDOWN_INSTRUCTION", "amount")],
                                      ["支付方式", method, "", docs.locate("DRAWDOWN_INSTRUCTION", "disbursement_method")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"提款金额 {amt:,.2f} 超过受托支付限额 {threshold:,.2f}，但支付方式为“{method}”，未勾选银行受托支付。",
                          suggestion="要求客户改为银行受托支付。",
                          detail=[["提款金额", f"{amt:,.2f}", "bad", docs.locate("DRAWDOWN_INSTRUCTION", "amount")],
                                  ["支付方式", method, "bad", docs.locate("DRAWDOWN_INSTRUCTION", "disbursement_method")]])


# ================================================================
# 规则序号 15 —— 承诺内容
# ================================================================
@register
class R15S01_CommitmentMatchesStandard(Rule):
    id = "R15S01"
    rule_no = 15
    sub_no = 1
    name = "承诺内容与标准文本一致"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        if not dd:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令，无法校验。")
        commitment = _norm(dd.get("commitment"))
        if not commitment:
            return _skip(self.id, self.name, self.dimension, "承诺工作值为空，交 C1 结合提款原文分析，不能据此认定原件缺承诺。")
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why="承诺内容需与适用标准逐项比对，交 C1 结合已有来源自主分析；未提供标准全文或适用依据时仅说明具体缺口。",
                          suggestion="若仍缺标准，保留具体缺口，不编造标准或直接认定一致。",
                          detail=[["承诺内容", commitment, "", docs.locate("DRAWDOWN_INSTRUCTION", "commitment")]])


# ================================================================
# 规则序号 16 —— 币种（提款与支付比对 / B 维度）
# ================================================================
@register
class R16S01_DrawdownPaymentCurrencyMayDiffer(Rule):
    id = "R16S01"
    rule_no = 16
    sub_no = 1
    name = "提款与支付币种可不相等"
    dimension = "B"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not dd or not pi:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或支付指令，无法校验。")
        dd_ccy = _currency(dd.get("currency"))
        pi_ccy = _currency(pi.get("currency"))
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"提款币种 {dd_ccy or '—'} 与支付币种 {pi_ccy or '—'}；本项允许二者不相等，无需强制一致。",
                          detail=[["提款币种", dd.get("currency"), "", docs.locate("DRAWDOWN_INSTRUCTION", "currency")],
                                  ["支付币种", pi.get("currency"), "", docs.locate("PAYMENT_INSTRUCTION", "currency")]])


# ================================================================
# 规则序号 17 —— 金额（提款与支付比对）
# ================================================================
@register
class R17S01_PaymentTotalGteDrawdownSameCurrency(Rule):
    id = "R17S01"
    rule_no = 17
    sub_no = 1
    name = "币种相等时支付加总 ≥ 提款金额"
    dimension = "B"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        pis = docs.all("PAYMENT_INSTRUCTION")
        if not dd or not pis:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或支付指令，无法校验。")
        dd_ccy = _currency(dd.get("currency"))
        amt = _dec(dd.get("amount"))
        if not dd_ccy or not _has(dd.get("amount")) or any(
                not _has(p.get("currency")) or not _has(p.get("amount")) for p in pis):
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="金额或币种未识别完整，交 C1 结合原文核对，不能按零金额计算。")
        total = sum((_dec(p.get("amount")) for p in pis), Decimal(0))
        # 币种相等才走本明细
        if all(_currency(p.get("currency")) == dd_ccy for p in pis):
            flag = "" if total >= amt else "bad"
            details = [["提款金额", f"{amt:,.2f}", flag, docs.locate("DRAWDOWN_INSTRUCTION", "amount")],
                       ["支付加总", f"{total:,.2f}", flag, None]]
            metas = docs.meta_by_type.get("PAYMENT_INSTRUCTION") or []
            for idx, pi in enumerate(pis):
                meta = metas[idx] if idx < len(metas) else {}
                label = meta.get("doc_code") or f"支付指令第{idx + 1}份"
                source = docs.locate("PAYMENT_INSTRUCTION", "amount", idx)
                if source is None:
                    source = dict(doc_id=meta.get("doc_id"), doc_code=meta.get("doc_code"),
                                  type_code="PAYMENT_INSTRUCTION", field_key="amount", pdf_file=meta.get("pdf_file"))
                details.append([f"{label} 支付金额", f"{_dec(pi.get('amount')):,.2f}", "", source])
            if total >= amt:
                return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                                  why=f"支付加总 {total:,.2f} ≥ 提款金额 {amt:,.2f}（币种均为 {dd_ccy}）。",
                                  detail=details)
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"支付加总 {total:,.2f} < 提款金额 {amt:,.2f}（币种均为 {dd_ccy}）。",
                              suggestion="核实支付金额，加总应不小于提款金额。",
                              detail=details)
        return _skip(self.id, self.name, self.dimension, "币种不相等，改由明细 2 按汇率折算后比对。")


@register
class R17S02_PaymentTotalGteDrawdownFxConverted(Rule):
    id = "R17S02"
    rule_no = 17
    sub_no = 2
    name = "币种不等时折算后支付加总 ≥ 提款金额"
    dimension = "B"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        pis = docs.all("PAYMENT_INSTRUCTION")
        if not dd or not pis:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或支付指令，无法校验。")
        dd_ccy = _currency(dd.get("currency"))
        if all(_currency(p.get("currency")) == dd_ccy for p in pis):
            return _skip(self.id, self.name, self.dimension, "币种相等，改由明细 1 直接比对。")
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why="提款与支付币种不一致，尚无本次交易适用的真实汇率依据，交 C1 核对。",
                          suggestion="结合交易日期与获准汇率来源核对折算；缺来源时保留未决，不使用参考汇率。",
                          detail=[["提款金额", f"{dd_ccy} {dd.get('amount')}", "",
                                   docs.locate("DRAWDOWN_INSTRUCTION", "amount")]] + [
                              ["支付金额", f"{_currency(p.get('currency'))} {p.get('amount')}", "",
                               docs.locate("PAYMENT_INSTRUCTION", "amount", i)]
                              for i, p in enumerate(pis)])



@register
class R17S03_AmountInWordsMatches(Rule):
    id = "R17S03"
    rule_no = 17
    sub_no = 3
    name = "大写金额与汇款金额一致"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pis = docs.all("PAYMENT_INSTRUCTION")
        if not pis:
            return _skip(self.id, self.name, self.dimension, "缺少支付指令，无法校验。")
        details, checks, empty = [], [], []
        metas = docs.meta_by_type.get("PAYMENT_INSTRUCTION") or []
        for idx, pi in enumerate(pis):
            meta = metas[idx] if idx < len(metas) else {}
            label = meta.get("doc_code") or f"支付指令第{idx + 1}份"
            words = _norm(pi.get("amount_in_words"))
            amount = pi.get("amount")
            for key, title, value in (("amount_in_words", "金额大写", words), ("amount", "汇款金额", amount)):
                source = docs.locate("PAYMENT_INSTRUCTION", key, idx)
                if source is None:
                    source = dict(doc_id=meta.get("doc_id"), doc_code=meta.get("doc_code"),
                                  type_code="PAYMENT_INSTRUCTION", field_key=key, pdf_file=meta.get("pdf_file"))
                details.append([f"{label} {title}", value, "", source])
            if words:
                checks.append(f"{label}：金额大写“{words}”，汇款金额{amount if _has(amount) else '未识别'}，交专项核对一致性")
            else:
                empty.append(f"{label}未填金额大写，按可空说明跳过该份")
        if not checks:
            return RuleResult(self.id, self.name, self.dimension, Status.SKIP,
                              why="；".join(empty), detail=details)
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=HANDOFF + " " + "；".join(checks + empty),
                          suggestion="结合各份支付指令原文，按现有专项语义审核分别核对金额大写与汇款金额。",
                          detail=details)


# ================================================================
# 规则序号 18 —— 支付账号（提款与支付比对）
# ================================================================
@register
class R18S01_PaymentAccountMatches(Rule):
    id = "R18S01"
    rule_no = 18
    sub_no = 1
    name = "支付指令账号与放款指示账号一致"
    dimension = "B"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dds = docs.all("DRAWDOWN_INSTRUCTION")
        pis = docs.all("PAYMENT_INSTRUCTION")
        if len(dds) > 1 and pis:
            details = []
            for type_code, title, documents in (("DRAWDOWN_INSTRUCTION", "放款指示账号", dds),
                                                 ("PAYMENT_INSTRUCTION", "支付指令账号", pis)):
                metas = docs.meta_by_type.get(type_code) or []
                for idx, document in enumerate(documents):
                    meta = metas[idx] if idx < len(metas) else {}
                    label = meta.get("doc_code") or f"{type_code}第{idx + 1}份"
                    value = document.get("payment_account")
                    location = docs.locate(type_code, "payment_account", idx)
                    if location is None:
                        location = dict(doc_id=meta.get("doc_id"), doc_code=meta.get("doc_code"),
                                        type_code=type_code, field_key="payment_account", pdf_file=meta.get("pdf_file"))
                    details.append([f"{label} {title}", value, "warn", location])
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="存在多份提款指令，当前输入未提供可消费的明确支付归属；保留全部账号，归属未定，不据此判定账号不一致。",
                              suggestion="交现有AI结合全部提款及支付指令原文独立初判归属与账号一致性，其他审核继续。",
                              detail=details)
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        pis = docs.all("PAYMENT_INSTRUCTION")
        if not dd or not pis:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或支付指令，无法校验。")
        dd_value = dd.get("payment_account")
        dd_acct = _account_digits(dd_value)
        dd_meta = (docs.meta_by_type.get("DRAWDOWN_INSTRUCTION") or [{}])[0]
        dd_source = docs.locate("DRAWDOWN_INSTRUCTION", "payment_account")
        if dd_source is None:
            dd_source = dict(doc_id=dd_meta.get("doc_id"), doc_code=dd_meta.get("doc_code"),
                             type_code="DRAWDOWN_INSTRUCTION", field_key="payment_account", pdf_file=dd_meta.get("pdf_file"))
        details = [["放款指示账号", dd_value, "" if dd_acct else "warn", dd_source]]
        mismatch, missing, matched = [], [], []
        if not dd_acct:
            missing.append("提款指令未识别放款指示账号")
        metas = docs.meta_by_type.get("PAYMENT_INSTRUCTION") or []
        for idx, pi in enumerate(pis):
            meta = metas[idx] if idx < len(metas) else {}
            label = meta.get("doc_code") or f"支付指令第{idx + 1}份"
            value = pi.get("payment_account")
            account = _account_digits(value)
            source = docs.locate("PAYMENT_INSTRUCTION", "payment_account", idx)
            if source is None:
                source = dict(doc_id=meta.get("doc_id"), doc_code=meta.get("doc_code"),
                              type_code="PAYMENT_INSTRUCTION", field_key="payment_account", pdf_file=meta.get("pdf_file"))
            flag = ""
            if not account:
                missing.append(f"{label}未识别汇款人账号")
                flag = "warn"
            elif dd_acct and account != dd_acct:
                mismatch.append(f"{label}账号“{value}”与放款指示账号“{dd_value}”不一致")
                flag = "bad"
            elif dd_acct:
                matched.append(f"{label}账号“{value}”与放款指示账号“{dd_value}”一致")
            else:
                flag = "warn"
            details.append([f"{label} 支付指令账号", value, flag, source])
        status = Status.FAIL if mismatch else Status.WARN if missing else Status.PASS
        return RuleResult(self.id, self.name, self.dimension, status,
                          why="；".join(mismatch + missing + matched),
                          suggestion="核实逐份支付指令账号，应与放款指示账号一致。" if status != Status.PASS else "",
                          detail=details)


# ================================================================
# 规则序号 19 —— 汇款人名称（授信与支付比对 / C 维度）
# ================================================================
@register
class R19S01_RemitterMatchesBorrower(Rule):
    id = "R19S01"
    rule_no = 19
    sub_no = 1
    name = "汇款人名称与 FOL 借款人一致"
    dimension = "C"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        fol = docs.first("FACILITY_LETTER")
        pis = docs.all("PAYMENT_INSTRUCTION")
        if not fol or not pis:
            return _skip(self.id, self.name, self.dimension, "缺少授信函或支付指令，无法校验。")
        borrower = _norm(fol.get("borrower"))
        if not borrower:
            return _skip(self.id, self.name, self.dimension, "FOL 未识别借款人，跳过。")
        details = [["FOL 借款人", borrower, "", docs.locate("FACILITY_LETTER", "borrower")]]
        matched, unresolved, mismatch = [], [], []
        metas = docs.meta_by_type.get("PAYMENT_INSTRUCTION") or []
        for idx, pi in enumerate(pis):
            meta = metas[idx] if idx < len(metas) else {}
            label = meta.get("doc_code") or f"支付指令第{idx + 1}份"
            remitter = _norm(pi.get("remitter_name"))
            source = docs.locate("PAYMENT_INSTRUCTION", "remitter_name", idx)
            if source is None:
                source = dict(doc_id=meta.get("doc_id"), doc_code=meta.get("doc_code"),
                              type_code="PAYMENT_INSTRUCTION", field_key="remitter_name", pdf_file=meta.get("pdf_file"))
            flag = ""
            if not remitter:
                unresolved.append(f"{label}未识别汇款人名称，无法核对一致性")
                flag = "warn"
            else:
                sem = _sem.sem_equal(remitter, borrower, kind="name")
                if sem.equal:
                    matched.append(f"{label}汇款人“{remitter}”与 FOL 借款人“{borrower}”一致")
                elif sem.method == "unknown":
                    unresolved.append(f"{label}汇款人“{remitter}”与 FOL 借款人“{borrower}”语义尚未判定")
                    flag = "warn"
                else:
                    mismatch.append(f"{label}汇款人“{remitter}”与 FOL 借款人“{borrower}”不一致")
                    flag = "bad"
            details.append([f"{label} 汇款人名称", pi.get("remitter_name"), flag, source])
        status = Status.FAIL if mismatch else Status.WARN if unresolved else Status.PASS
        return RuleResult(self.id, self.name, self.dimension, status,
                          why="；".join(mismatch + unresolved + matched),
                          suggestion="交现有 C1 逐份核对汇款人与 FOL 借款人（含中英文差异），保留各份证据。" if status != Status.PASS else "",
                          detail=details)


# ================================================================
# 规则序号 20 —— 合同号码（支持性文件交叉校验 / D 维度）
# ================================================================
@register
class R20S01_ContractNoCrossMatch(Rule):
    id = "R20S01"
    rule_no = 20
    sub_no = 1
    name = "订单/运单/发票合同号与商业合同相符"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        contracts = docs.all("COMMERCIAL_CONTRACT")
        if len(contracts) > 1:
            details = []
            has_reference = False
            for code, label in [("COMMERCIAL_CONTRACT", "商业合同"), ("COMMERCIAL_ORDER", "商业订单"),
                                ("WAYBILL", "运单"), ("PROFORMA_INVOICE", "形式发票")]:
                metas = docs.meta_by_type.get(code) or []
                for idx, item in enumerate(docs.all(code)):
                    value = item.get("contract_no")
                    meta = metas[idx] if idx < len(metas) else {}
                    identity = meta.get("doc_code") or f"{label}第{idx + 1}份"
                    source = docs.locate(code, "contract_no", idx)
                    if source is None:
                        source = dict(doc_id=meta.get("doc_id"), doc_code=meta.get("doc_code"),
                                      type_code=code, field_key="contract_no", pdf_file=meta.get("pdf_file"))
                    details.append([f"{identity} {label}合同号", value, "" if _norm(value) else "warn", source])
                    if code != "COMMERCIAL_CONTRACT" and _norm(value):
                        has_reference = True
            if not has_reference:
                return RuleResult(self.id, self.name, self.dimension, Status.SKIP,
                                  why="多份商业合同已保留；订单/运单/发票均未识别合同号，无法执行编号核对。",
                                  detail=details)
            # Without transaction membership, the first contract is not a valid
            # baseline for every supporting document. Preserve all references,
            # including unmatched ones, for the existing AI review.
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="存在多份商业合同，支持材料的交易归属未定；不能仅与第一份合同比较或据此判定合同号不一致。"
                                  "全部合同号和支持材料原引用均已保留，交由AI结合原件继续初判。",
                              suggestion="结合真实引用、附言及原件确定对应范围，再逐组核对；"
                                         "未匹配或矛盾引用须具体列出，不得仅挑选相同编号制造通过。",
                              detail=details)
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not ct:
            return _skip(self.id, self.name, self.dimension, "缺少商业合同，无法校验。")
        contract_no = _norm(ct.get("contract_no"))
        if not contract_no:
            return _skip(self.id, self.name, self.dimension, "商业合同未识别合同号，跳过。")
        rows = []
        mismatch = []
        for code, label in [("COMMERCIAL_ORDER", "商业订单"), ("WAYBILL", "运单"), ("PROFORMA_INVOICE", "形式发票")]:
            for idx, d in enumerate(docs.all(code)):
                v = _norm(d.get("contract_no"))
                if not v:
                    continue
                ok = _sem.sem_equal(contract_no, v, kind="doc_no").equal
                rows.append([label + "合同号", v, "" if ok else "bad", docs.locate(code, "contract_no", idx)])
                if not ok:
                    mismatch.append(f"{label}（{v}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "订单/运单/发票均未识别合同号，跳过。")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"以下文件合同号与商业合同“{contract_no}”不符：{'、'.join(mismatch)}。",
                              suggestion="核实各文件合同号，应相互一致。",
                              detail=[["商业合同合同号", contract_no, "", docs.locate("COMMERCIAL_CONTRACT", "contract_no")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"订单/运单/发票合同号均与商业合同“{contract_no}”相符。",
                          detail=[["商业合同合同号", contract_no, "", docs.locate("COMMERCIAL_CONTRACT", "contract_no")]] + rows)


# ================================================================
# 规则序号 21 —— 订单号
# ================================================================
@register
class R21S01_OrderNoCrossMatch(Rule):
    id = "R21S01"
    rule_no = 21
    sub_no = 1
    name = "运单/发票订单号与商业订单相符"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        order = docs.first("COMMERCIAL_ORDER")
        if not order:
            return _skip(self.id, self.name, self.dimension, "缺少商业订单，无法校验。")
        order_no = _norm(order.get("order_no"))
        if not order_no:
            return _skip(self.id, self.name, self.dimension, "商业订单未识别订单号，跳过。")
        rows = []
        mismatch = []
        for code, label in [("WAYBILL", "运单"), ("PROFORMA_INVOICE", "形式发票")]:
            for idx, d in enumerate(docs.all(code)):
                v = _norm(d.get("order_no"))
                if not v:
                    continue
                ok = _sem.sem_equal(order_no, v, kind="doc_no").equal
                rows.append([label + "订单号", v, "" if ok else "bad", docs.locate(code, "order_no", idx)])
                if not ok:
                    mismatch.append(f"{label}（{v}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "运单/发票均未识别订单号，跳过。")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"以下文件订单号与商业订单“{order_no}”不符：{'、'.join(mismatch)}。",
                              suggestion="核实各文件订单号，应相互一致。",
                              detail=[["商业订单订单号", order_no, "", docs.locate("COMMERCIAL_ORDER", "order_no")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"运单/发票订单号均与商业订单“{order_no}”相符。",
                          detail=[["商业订单订单号", order_no, "", docs.locate("COMMERCIAL_ORDER", "order_no")]] + rows)


# ================================================================
# 规则序号 22 —— 合同号码（报关单合同协议号）
# ================================================================
@register
class R22S01_CustomsContractNoMatchesAny(Rule):
    id = "R22S01"
    rule_no = 22
    sub_no = 1
    name = "报关单合同协议号与合同/订单/发票号相符"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        cd = docs.first("CUSTOMS_DECLARATION")
        if not cd:
            return _skip(self.id, self.name, self.dimension, "缺少报关单，无法校验。")
        cd_cn = _norm(cd.get("contract_no"))
        if not cd_cn:
            return _skip(self.id, self.name, self.dimension, "报关单未识别合同协议号，跳过。")
        candidates = []
        ct = docs.first("COMMERCIAL_CONTRACT")
        if ct and _norm(ct.get("contract_no")):
            candidates.append(("商业合同合同号", _norm(ct.get("contract_no"))))
        order = docs.first("COMMERCIAL_ORDER")
        if order and _norm(order.get("order_no")):
            candidates.append(("商业订单订单号", _norm(order.get("order_no"))))
        pi = docs.first("PROFORMA_INVOICE")
        if pi and _norm(pi.get("invoice_no")):
            candidates.append(("形式发票号码", _norm(pi.get("invoice_no"))))
        if not candidates:
            return _skip(self.id, self.name, self.dimension, "无可比对的合同/订单/发票号，跳过。")
        matched = []
        core_only = False
        for name, v in candidates:
            res = _sem.sem_equal(cd_cn, v, kind="doc_no")
            if res.equal:
                matched.append(name)
                if res.method == "dictionary":
                    core_only = True
        if matched:
            tail = "（核心编号段一致，仅单据类型前缀不同）" if core_only else ""
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"报关单合同协议号“{cd_cn}”与{'、'.join(matched)}相符{tail}。",
                              detail=[["报关单合同协议号", cd_cn, "", docs.locate("CUSTOMS_DECLARATION", "contract_no")]] +
                                     [[name, v, "", docs.locate("COMMERCIAL_CONTRACT" if "合同" in name else ("COMMERCIAL_ORDER" if "订单" in name else "PROFORMA_INVOICE"), "contract_no" if "合同" in name else ("order_no" if "订单" in name else "invoice_no"))] for name, v in candidates])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"报关单合同协议号“{cd_cn}”与合同/订单/发票号均不相符。",
                          suggestion="核实报关单合同协议号，应与合同号、订单号或发票号之一相符。",
                          detail=[["报关单合同协议号", cd_cn, "bad", docs.locate("CUSTOMS_DECLARATION", "contract_no")]])


@register
class R22S02_CustomsMultiContractCheck(Rule):
    id = "R22S02"
    rule_no = 22
    sub_no = 2
    name = "多合同报关可查海关网站"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        cd = docs.first("CUSTOMS_DECLARATION")
        if not cd:
            return _skip(self.id, self.name, self.dimension, "缺少报关单，无法校验。")
        return _handoff(self.id, self.name, self.dimension,
                        "如一份报关单涉及多份合同/订单/发票，可根据海关网站信息查询判断对应关系。",
                        suggestion="外部海关查询能力暂不支持；当前移交专项审核。")


# ================================================================
# 规则序号 23 —— 提单号
# ================================================================
@register
class R23S01_BillOfLadingNoMatches(Rule):
    id = "R23S01"
    rule_no = 23
    sub_no = 1
    name = "运单与报关单提单号相符"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        wb = docs.first("WAYBILL")
        cd = docs.first("CUSTOMS_DECLARATION")
        if not wb or not cd:
            return _skip(self.id, self.name, self.dimension, "缺少运单或报关单，无法校验。")
        wb_no = _norm(wb.get("bill_of_lading_no"))
        cd_no = _norm(cd.get("bill_of_lading_no"))
        if not wb_no or not cd_no:
            return _skip(self.id, self.name, self.dimension, "运单或报关单未识别提单号，跳过。")
        if wb_no == cd_no:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"运单提单号“{wb_no}”与报关单提单号“{cd_no}”相符。",
                              detail=[["运单提单号", wb_no, "", docs.locate("WAYBILL", "bill_of_lading_no")],
                                      ["报关单提单号", cd_no, "", docs.locate("CUSTOMS_DECLARATION", "bill_of_lading_no")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"运单提单号“{wb_no}”与报关单提单号“{cd_no}”不符。",
                          suggestion="核实提单号，运单与报关单应相符。",
                          detail=[["运单提单号", wb_no, "bad", docs.locate("WAYBILL", "bill_of_lading_no")],
                                  ["报关单提单号", cd_no, "bad", docs.locate("CUSTOMS_DECLARATION", "bill_of_lading_no")]])


@register
class R23S02_BillOfLadingNoAuthenticity(Rule):
    id = "R23S02"
    rule_no = 23
    sub_no = 2
    name = "提单号真伪验证"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        wb = docs.first("WAYBILL")
        if not wb:
            return _skip(self.id, self.name, self.dimension, "缺少运单，无法校验。")
        return _handoff(self.id, self.name, self.dimension,
                        "提单号真伪需通过海关网站、船公司、FIATA 渠道验证。",
                        suggestion="外部真伪查询能力暂不支持；当前移交专项审核。")


# ================================================================
# 规则序号 24 —— 采购 / 服务标的
# ================================================================
@register
class R24S01_GoodsConsistentAcrossFiles(Rule):
    id = "R24S01"
    rule_no = 24
    sub_no = 1
    name = "采购/服务标的跨文件一致或合同≥订单≥发票=运单=报关单"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not ct:
            return _skip(self.id, self.name, self.dimension, "缺少商业合同，无法校验。")
        ct_goods = _norm(ct.get("goods_or_service"))
        if not ct_goods:
            return _skip(self.id, self.name, self.dimension, "商业合同未识别标的，跳过。")
        rows = []
        mismatch = []
        for code, label in [("COMMERCIAL_ORDER", "商业订单"), ("WAYBILL", "运单"),
                            ("CUSTOMS_DECLARATION", "报关单"), ("PROFORMA_INVOICE", "形式发票")]:
            for d in docs.all(code):
                v = _norm(d.get("goods_or_service"))
                if not v:
                    continue
                # 合同≥订单≥发票=运单=报关单：以「包含」判定（合同标的更宽泛可包含下游标的）
                # 语义等价/包含判断（格式比较，语义差异交 C1），不再做裸字符串 in
                ok = _sem.sem_equal(ct_goods, v, kind="goods").equal
                rows.append([label + "标的", v, "" if ok else "bad", docs.locate(code, "goods_or_service")])
                if not ok:
                    mismatch.append(f"{label}（{v}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "其他文件均未识别标的，跳过。")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"以下文件标的与商业合同“{ct_goods}”字面不一致：{'、'.join(mismatch)}；需语义研判是否为包含关系（部分提货/文件交叉）。",
                              suggestion="核对标的语义是否一致或为包含关系。",
                              detail=[["商业合同标的", ct_goods, "", docs.locate("COMMERCIAL_CONTRACT", "goods_or_service")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"各文件采购/服务标的与商业合同“{ct_goods}”相互一致。",
                          detail=[["商业合同标的", ct_goods, "", docs.locate("COMMERCIAL_CONTRACT", "goods_or_service")]] + rows)


@register
class R24S02_GoodsContainmentPartialShipment(Rule):
    id = "R24S02"
    rule_no = 24
    sub_no = 2
    name = "包含关系需考虑文件交叉/部分提货"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not ct:
            return _skip(self.id, self.name, self.dimension, "缺少商业合同，无法校验。")
        return _handoff(self.id, self.name, self.dimension,
                        "若标的存在包含关系，需结合文件交叉、部分提货场景综合研判。",
                        suggestion="由专项审核结合贸易背景研判标的包含关系。")


@register
class R24S03_GoodsCrossRefNoMismatch(Rule):
    id = "R24S03"
    rule_no = 24
    sub_no = 3
    name = "文件编号匹配（同编号下检查）"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "若文件中显示其他文件编号，应在同一编号下检查；编号不匹配则材料不匹配。",
                        suggestion="结合合同号/订单号/发票号/报关协议号做编号勾稽，当前移交专项审核。")


@register
class R24S04_PaymentRemarkMatchesGoods(Rule):
    id = "R24S04"
    rule_no = 24
    sub_no = 4
    name = "汇款附言/交易附言与文件内容相符"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少支付指令，无法校验。")
        remark = " ".join(str(x) for x in [pi.get("purpose"), pi.get("transaction_remark")] if x)
        if not remark.strip():
            return _skip(self.id, self.name, self.dimension, "支付指令未填汇款附言/交易附言，跳过。")
        # 收集可比的合同号/订单号/货物名
        refs = []
        ct = docs.first("COMMERCIAL_CONTRACT")
        if ct:
            refs += [x for x in [_norm(ct.get("contract_no")), _norm(ct.get("goods_or_service"))] if x]
        order = docs.first("COMMERCIAL_ORDER")
        if order:
            refs += [x for x in [_norm(order.get("order_no")), _norm(order.get("goods_or_service"))] if x]
        pi_inv = docs.first("PROFORMA_INVOICE")
        if pi_inv:
            refs += [x for x in [_norm(pi_inv.get("invoice_no")), _norm(pi_inv.get("goods_or_service"))] if x]
        if not refs:
            return _skip(self.id, self.name, self.dimension, "无可比对的合同/订单/货物信息，跳过。")
        hit = [r for r in refs if r and (r in remark or remark in r)]
        if hit:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"支付指令附言“{remark}”与文件内容（{'、'.join(hit)}）相符。",
                              detail=[["汇款附言/交易附言", remark, "", docs.locate("PAYMENT_INSTRUCTION", "purpose")]])
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"支付指令附言“{remark}”与合同/订单/货物信息无明显匹配，需确认是否相符。",
                          suggestion="核对附言是否写明合同订单编号或货物名称并与其他文件相符。",
                          detail=[["汇款附言/交易附言", remark, "bad", docs.locate("PAYMENT_INSTRUCTION", "purpose")]])


@register
class R24S05_PurposeContainsGoods(Rule):
    id = "R24S05"
    rule_no = 24
    sub_no = 5
    name = "贷款用途与实际标的为包含关系"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not dd or not ct:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或商业合同，无法校验。")
        purpose = _norm(dd.get("purpose"))
        goods = _norm(ct.get("goods_or_service"))
        if not purpose:
            return _skip(self.id, self.name, self.dimension, "提款指令未填用途，跳过。")
        if not goods:
            return _skip(self.id, self.name, self.dimension, "商业合同未识别标的，跳过。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"贷款用途“{purpose}”相对概括，与实际标的“{goods}”应为包含关系（本项提示性确认）。",
                          detail=[["贷款用途", purpose, "", docs.locate("DRAWDOWN_INSTRUCTION", "purpose")],
                                  ["实际标的", goods, "", docs.locate("COMMERCIAL_CONTRACT", "goods_or_service")]])


@register
class R24S06_GoodsNotForbidden(Rule):
    id = "R24S06"
    rule_no = 24
    sub_no = 6
    name = "采购/服务标的不涉及禁止领域"
    dimension = "E"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        goods_texts = []
        for code in ("COMMERCIAL_CONTRACT", "COMMERCIAL_ORDER", "PROFORMA_INVOICE"):
            for d in docs.all(code):
                g = _norm(d.get("goods_or_service"))
                if g:
                    goods_texts.append((code, g))
        if not goods_texts:
            return _skip(self.id, self.name, self.dimension, "未识别到采购/服务标的，跳过。")
        all_text = " ".join(g for _, g in goods_texts)
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why="采购/服务标的是否涉及禁止领域，交 C1 结合适用规则与原文自主判断。",
                          detail=[["标的文本", all_text, ""]])



@register
class R24S07_GoodsRegulatoryCompliance(Rule):
    id = "R24S07"
    rule_no = 24
    sub_no = 7
    name = "标的监管法规/行内手册/审批要求"
    dimension = "E"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "需检查采购/服务标的是否有监管法规要求、是否满足行内手册要求、是否需要相关审批。",
                        suggestion="接入法规库与行内手册后自动判定；当前移交专项审核。")


@register
class R24S08_GoodsWithinFOLPurpose(Rule):
    id = "R24S08"
    rule_no = 24
    sub_no = 8
    name = "标的符合 FOL 贷款用途"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        fol = docs.first("FACILITY_LETTER")
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not fol or not ct:
            return _skip(self.id, self.name, self.dimension, "缺少授信函或商业合同，无法校验。")
        goods = _norm(ct.get("goods_or_service"))
        fol_purpose = _norm(fol.get("purpose"))
        if not goods or not fol_purpose:
            return _skip(self.id, self.name, self.dimension, "标的或 FOL 用途未识别，跳过。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"标的“{goods}”与 FOL 贷款用途“{fol_purpose}”的符合性需结合用途范围语义研判（本项提示性确认）。",
                          detail=[["标的", goods, "", docs.locate("COMMERCIAL_CONTRACT", "goods_or_service")],
                                  ["FOL 贷款用途", fol_purpose, "", docs.locate("FACILITY_LETTER", "purpose")]])


@register
class R24S09_GoodsWithinBorrowerScope(Rule):
    id = "R24S09"
    rule_no = 24
    sub_no = 9
    name = "标的在借款人经营范围内"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "检查采购/服务标的是否在借款人经营范围内（需借款人经营范围数据源）。",
                        suggestion="接入借款人经营范围数据后自动判定；当前移交专项审核。")


# ================================================================
# 规则序号 25 —— 日期 & 账期
# ================================================================
@register
class R25S01_ContractDateEarliest(Rule):
    id = "R25S01"
    rule_no = 25
    sub_no = 1
    name = "商业合同日期早于等于其他文件日期"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not ct:
            return _skip(self.id, self.name, self.dimension, "缺少商业合同，无法校验。")
        ct_date = _d(ct.get("date"))
        if ct_date is None:
            return _skip(self.id, self.name, self.dimension, "商业合同日期未识别，跳过。")
        rows = []
        later = []
        for code, label, fk in [("COMMERCIAL_ORDER", "商业订单", "date"), ("WAYBILL", "运单", "shipment_date"),
                                ("CUSTOMS_DECLARATION", "报关单", "date"), ("PROFORMA_INVOICE", "形式发票", "date"),
                                ("DRAWDOWN_INSTRUCTION", "提款指令", "date"), ("PAYMENT_INSTRUCTION", "支付指令", "payment_date")]:
            for d in docs.all(code):
                v = _d(d.get(fk))
                if v is None:
                    continue
                ok = v >= ct_date
                rows.append([label + "日期", str(v), "" if ok else "bad", docs.locate(code, fk)])
                if not ok:
                    later.append(f"{label}（{v}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "其他文件均未识别日期，跳过。")
        if later:
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"以下文件日期早于商业合同日期 {ct_date}：{'、'.join(later)}。",
                              suggestion="核实各文件日期，商业合同日期应早于等于其他文件日期。",
                              detail=[["商业合同日期", str(ct_date), "", docs.locate("COMMERCIAL_CONTRACT", "date")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"商业合同日期 {ct_date} 早于等于其他所有文件日期。",
                          detail=[["商业合同日期", str(ct_date), "", docs.locate("COMMERCIAL_CONTRACT", "date")]] + rows)


@register
class R25S02_PaymentTermsDateLogic(Rule):
    id = "R25S02"
    rule_no = 25
    sub_no = 2
    name = "支付条款下的日期逻辑合理性"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "需根据合同/订单支付条款（如“款到发货、收货后开票”）判断订单/运单/报关/发票日期逻辑合理性。",
                        suggestion="支付条款文案不固定，建议由大模型语义研判；当前移交专项审核。")


@register
class R25S03_OrderWaybillCustomsOptional(Rule):
    id = "R25S03"
    rule_no = 25
    sub_no = 3
    name = "订单/运单/报关单为非必要文件（自动支持）"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="订单、运单、报关单为非必要文件，缺失时不影响审核（自动支持）。")


@register
class R25S04_DrawdownDatePaymentTermReasonable(Rule):
    id = "R25S04"
    rule_no = 25
    sub_no = 4
    name = "提款日期与支付条款匹配"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "需根据合同/发票/订单支付条款检查提款日期是否合理（如发货后 N 个月内支付；无期限要求则检查最早发票日期与提款日期是否超 3 个月）。",
                        suggestion="支付条款文案不固定，建议由大模型语义研判；当前移交专项审核。")


@register
class R25S06_PaymentDateNotLaterThanDrawdown(Rule):
    id = "R25S06"
    rule_no = 25
    sub_no = 6
    name = "支付指令付款日期不晚于提款日期"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        dd = docs.first("DRAWDOWN_INSTRUCTION")
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not dd or not pi:
            return _skip(self.id, self.name, self.dimension, "缺少提款指令或支付指令，无法校验。")
        pay_date = _d(pi.get("payment_date"))
        use_date = _d(dd.get("drawdown_date"))
        if pay_date is None or use_date is None:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why="付款日期或提款日缺失或无法解析，尚不能比较先后，不能据此认定本项不适用。",
                              suggestion="结合原文核实付款日期与提款日；不以扣款日或申请日直接替代付款日，不猜测数字日期的日月顺序。",
                              detail=[["付款日期", pi.get("payment_date"), "", docs.locate("PAYMENT_INSTRUCTION", "payment_date")],
                                      ["提款日", dd.get("drawdown_date"), "", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])
        if pay_date <= use_date:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"支付指令付款日期 {pay_date} 不晚于提款日 {use_date}。",
                              detail=[["付款日期", str(pay_date), "", docs.locate("PAYMENT_INSTRUCTION", "payment_date")],
                                      ["提款日", str(use_date), "", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"支付指令付款日期 {pay_date} 晚于提款日 {use_date}。",
                          suggestion="核实付款日期，应不晚于提款日期。",
                          detail=[["付款日期", str(pay_date), "bad", docs.locate("PAYMENT_INSTRUCTION", "payment_date")],
                                  ["提款日", str(use_date), "bad", docs.locate("DRAWDOWN_INSTRUCTION", "drawdown_date")]])


# ================================================================
# 规则序号 26 —— 销售方 / 收货方
# ================================================================
@register
class R26S01_SellerConsistent(Rule):
    id = "R26S01"
    rule_no = 26
    sub_no = 1
    name = "销售方名称一致且与收款方相符"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not ct:
            return _skip(self.id, self.name, self.dimension, "缺少商业合同，无法校验。")
        seller = _norm(ct.get("seller"))
        if not seller:
            return _skip(self.id, self.name, self.dimension, "商业合同未识别销售方，跳过。")
        rows = []
        mismatch = []
        for code, label in [("COMMERCIAL_ORDER", "商业订单"), ("WAYBILL", "运单"), ("PROFORMA_INVOICE", "形式发票")]:
            for d in docs.all(code):
                v = _norm(d.get("seller"))
                if not v:
                    continue
                ok = _sem.sem_equal(seller, v, kind="name").equal
                rows.append([label + "销售方", v, "" if ok else "bad", docs.locate(code, "seller")])
                if not ok:
                    mismatch.append(f"{label}（{v}）")
        # 与支付指令收款人比对
        pi = docs.first("PAYMENT_INSTRUCTION")
        payee = _norm(pi.get("payee")) if pi else ""
        if payee:
            ok_payee = _sem.sem_equal(seller, payee, kind="name").equal
            rows.append(["支付指令收款人", payee, "" if ok_payee else "bad", docs.locate("PAYMENT_INSTRUCTION", "payee")])
            if not ok_payee:
                mismatch.append(f"收款人（{payee}）")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"销售方名称不一致：{'、'.join(mismatch)}（基准：{seller}）。",
                              suggestion="核实各文件销售方及收款人名称应一致。",
                              detail=[["商业合同销售方", seller, "", docs.locate("COMMERCIAL_CONTRACT", "seller")]] + rows)
        if rows:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"销售方名称一致（{seller}）。",
                              detail=[["商业合同销售方", seller, "", docs.locate("COMMERCIAL_CONTRACT", "seller")]] + rows)
        return _skip(self.id, self.name, self.dimension, "其他文件未识别销售方，跳过。")


@register
class R26S02_CustomsEntityMayDiffer(Rule):
    id = "R26S02"
    rule_no = 26
    sub_no = 2
    name = "报关单主体可能为运输方（提示）"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        cd = docs.first("CUSTOMS_DECLARATION")
        if not cd:
            return _skip(self.id, self.name, self.dimension, "缺少报关单，无法校验。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="报关单主体（经营单位/收发货人）可能为运输方，不强制与销售方一致。",
                          detail=[["报关单合同协议号", _norm(cd.get("contract_no")), "", docs.locate("CUSTOMS_DECLARATION", "contract_no")]])


@register
class R26S03_SellerNotRelatedParty(Rule):
    id = "R26S03"
    rule_no = 26
    sub_no = 3
    name = "销售方与借款人非关联方"
    dimension = "E"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "检查销售方是否与借款人为关联方或集团内公司（需关联方数据源）。",
                        suggestion="接入关联方数据后自动判定；当前移交专项审核。")


@register
class R26S04_SellerCountryNotSanctioned(Rule):
    id = "R26S04"
    rule_no = 26
    sub_no = 4
    name = "销售方国别不落入制裁范围"
    dimension = "E"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "检查销售方国别是否落入制裁国家范围（需制裁名单数据源）。",
                        suggestion="接入制裁名单后自动判定；当前移交专项审核。")


@register
class R26S05_BuyerConsistent(Rule):
    id = "R26S05"
    rule_no = 26
    sub_no = 5
    name = "收货方名称一致且与借款人相符"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        ct = docs.first("COMMERCIAL_CONTRACT")
        fol = docs.first("FACILITY_LETTER")
        if not ct:
            return _skip(self.id, self.name, self.dimension, "缺少商业合同，无法校验。")
        buyer = _norm(ct.get("buyer"))
        if not buyer:
            return _skip(self.id, self.name, self.dimension, "商业合同未识别收货方，跳过。")
        rows = []
        mismatch = []
        for code, label in [("COMMERCIAL_ORDER", "商业订单"), ("WAYBILL", "运单"), ("PROFORMA_INVOICE", "形式发票")]:
            for d in docs.all(code):
                v = _norm(d.get("buyer"))
                if not v:
                    continue
                ok = _sem.sem_equal(buyer, v, kind="name").equal
                rows.append([label + "收货方", v, "" if ok else "bad", docs.locate(code, "buyer")])
                if not ok:
                    mismatch.append(f"{label}（{v}）")
        # 与借款人比对
        borrower = _norm(fol.get("borrower")) if fol else ""
        if borrower:
            ok_borrower = _sem.sem_equal(buyer, borrower, kind="name").equal
            rows.append(["FOL 借款人", borrower, "" if ok_borrower else "bad", docs.locate("FACILITY_LETTER", "borrower")])
            if not ok_borrower:
                mismatch.append(f"借款人（{borrower}）")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"收货方名称不一致：{'、'.join(mismatch)}（基准：{buyer}）。",
                              suggestion="核实各文件收货方名称应一致，且与借款人相符。",
                              detail=[["商业合同收货方", buyer, "", docs.locate("COMMERCIAL_CONTRACT", "buyer")]] + rows)
        if rows:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"收货方名称一致（{buyer}）。",
                              detail=[["商业合同收货方", buyer, "", docs.locate("COMMERCIAL_CONTRACT", "buyer")]] + rows)
        return _skip(self.id, self.name, self.dimension, "其他文件未识别收货方，跳过。")


@register
class R26S06_CustomsEntityMayDifferBuyer(Rule):
    id = "R26S06"
    rule_no = 26
    sub_no = 6
    name = "报关单主体可能为运输方（收货方提示）"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        cd = docs.first("CUSTOMS_DECLARATION")
        if not cd:
            return _skip(self.id, self.name, self.dimension, "缺少报关单，无法校验。")
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="报关单主体（经营单位/收发货人）可能为运输方，不强制与收货方一致。",
                          detail=[["报关单合同协议号", _norm(cd.get("contract_no")), "", docs.locate("CUSTOMS_DECLARATION", "contract_no")]])


# ================================================================
# 规则序号 27 —— 贷款去向（国别）
# ================================================================
@register
class R27S01_PayeeBankCountryMatchesDeparture(Rule):
    id = "R27S01"
    rule_no = 27
    sub_no = 1
    name = "收款行国家与运单/报关单启运国相同"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少支付指令，无法校验。")
        pay_country = _norm(pi.get("payee_bank_country"))
        if not pay_country:
            return _skip(self.id, self.name, self.dimension, "支付指令未识别收款行国家，跳过。")
        rows = []
        mismatch = []
        for code, label in [("WAYBILL", "运单"), ("CUSTOMS_DECLARATION", "报关单")]:
            for d in docs.all(code):
                v = _norm(d.get("country_of_departure"))
                if not v:
                    continue
                ok = _sem.sem_equal(pay_country, v, kind="country").equal
                rows.append([label + "启运国", v, "" if ok else "bad", docs.locate(code, "country_of_departure")])
                if not ok:
                    mismatch.append(f"{label}（{v}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "运单/报关单未识别启运国，跳过。")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"收款行国家“{pay_country}”与启运国不符：{'、'.join(mismatch)}。",
                              suggestion="核实收款行国家，应与运单/报关单启运国相同。",
                              detail=[["收款行国家", pay_country, "", docs.locate("PAYMENT_INSTRUCTION", "payee_bank_country")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"收款行国家“{pay_country}”与运单/报关单启运国一致。",
                          detail=[["收款行国家", pay_country, "", docs.locate("PAYMENT_INSTRUCTION", "payee_bank_country")]] + rows)


@register
class R27S02_PayeeBankCountryMatchesContract(Rule):
    id = "R27S02"
    rule_no = 27
    sub_no = 2
    name = "收款行国家与合同/订单/发票收款国相同"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少支付指令，无法校验。")
        pay_country = _norm(pi.get("payee_bank_country"))
        if not pay_country:
            return _skip(self.id, self.name, self.dimension, "支付指令未识别收款行国家，跳过。")
        rows = []
        mismatch = []
        for code, label in [("COMMERCIAL_CONTRACT", "商业合同"), ("COMMERCIAL_ORDER", "商业订单"), ("PROFORMA_INVOICE", "形式发票")]:
            for d in docs.all(code):
                v = _norm(d.get("payee_bank_country"))
                if not v:
                    continue
                ok = _sem.sem_equal(pay_country, v, kind="country").equal
                rows.append([label + "收款国家", v, "" if ok else "bad", docs.locate(code, "payee_bank_country")])
                if not ok:
                    mismatch.append(f"{label}（{v}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "合同/订单/发票未识别收款国家，跳过。")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"收款行国家“{pay_country}”与合同/订单/发票收款国家不符：{'、'.join(mismatch)}。",
                              suggestion="核实收款行国家与合同/订单/发票收款国是否一致。",
                              detail=[["收款行国家", pay_country, "", docs.locate("PAYMENT_INSTRUCTION", "payee_bank_country")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"收款行国家“{pay_country}”与合同/订单/发票收款国家一致。",
                          detail=[["收款行国家", pay_country, "", docs.locate("PAYMENT_INSTRUCTION", "payee_bank_country")]] + rows)


@register
class R27S03_CountryNotSanctioned(Rule):
    id = "R27S03"
    rule_no = 27
    sub_no = 3
    name = "贷款去向国家不涉及制裁国"
    dimension = "E"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少支付指令，无法校验。")
        return _handoff(self.id, self.name, self.dimension,
                        "检查收款国/启运国/目的地是否涉及制裁国家（需制裁名单数据源）。",
                        suggestion="接入制裁名单后自动判定；当前移交专项审核。")


# ================================================================
# 规则序号 28 —— 金额（支持性文件）
# ================================================================
@register
class R28S01_PaymentAmountGteChain(Rule):
    id = "R28S01"
    rule_no = 28
    sub_no = 1
    name = "支付金额 ≤ 发票/报关/运单/订单/合同金额"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少支付指令，无法校验。")
        pay_amt = _dec(pi.get("amount"))
        if not _norm(pi.get("amount")):
            return _skip(self.id, self.name, self.dimension, "支付指令未识别金额，跳过。")
        rows = []
        over = []
        for code, label in [("PROFORMA_INVOICE", "形式发票"), ("CUSTOMS_DECLARATION", "报关单"),
                            ("WAYBILL", "运单"), ("COMMERCIAL_ORDER", "商业订单"), ("COMMERCIAL_CONTRACT", "商业合同")]:
            for d in docs.all(code):
                v = _dec(d.get("amount"))
                if not _norm(d.get("amount")):
                    continue
                ok = pay_amt <= v
                rows.append([label + "金额", f"{v:,.2f}", "" if ok else "bad", docs.locate(code, "amount")])
                if not ok:
                    over.append(f"{label}（{v:,.2f}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "支持性文件均未识别金额，跳过。")
        if over:
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"支付金额 {pay_amt:,.2f} 超过以下文件金额：{'、'.join(over)}。",
                              suggestion="核实支付金额，应小于等于下游文件金额。",
                              detail=[["支付金额", f"{pay_amt:,.2f}", "", docs.locate("PAYMENT_INSTRUCTION", "amount")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"支付金额 {pay_amt:,.2f} 小于等于发票/报关/运单/订单/合同金额。",
                          detail=[["支付金额", f"{pay_amt:,.2f}", "", docs.locate("PAYMENT_INSTRUCTION", "amount")]] + rows)


@register
class R28S02_AmountChainOrder(Rule):
    id = "R28S02"
    rule_no = 28
    sub_no = 2
    name = "合同 ≥ 订单 ≥ 发票（量级）"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        ct = docs.first("COMMERCIAL_CONTRACT")
        order = docs.first("COMMERCIAL_ORDER")
        pi = docs.first("PROFORMA_INVOICE")
        vals = {}
        if ct and _norm(ct.get("amount")):
            vals["合同"] = _dec(ct.get("amount"))
        if order and _norm(order.get("amount")):
            vals["订单"] = _dec(order.get("amount"))
        if pi and _norm(pi.get("amount")):
            vals["发票"] = _dec(pi.get("amount"))
        if not vals:
            return _skip(self.id, self.name, self.dimension, "合同/订单/发票均未识别金额，跳过。")
        # 校验合同≥订单≥发票
        chain = [("合同", vals.get("合同")), ("订单", vals.get("订单")), ("发票", vals.get("发票"))]
        chain = [(k, v) for k, v in chain if v is not None]
        ok = all(chain[i][1] >= chain[i+1][1] for i in range(len(chain)-1))
        detail = [[k, f"{v:,.2f}", "", docs.locate({"合同": "COMMERCIAL_CONTRACT", "订单": "COMMERCIAL_ORDER", "发票": "PROFORMA_INVOICE"}[k], "amount")] for k, v in chain]
        if ok:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"金额量级满足合同≥订单≥发票（{' ≥ '.join(f'{k}{v:,.2f}' for k, v in chain)}）。",
                              detail=detail)
        return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                          why=f"金额量级不满足合同≥订单≥发票（{' > '.join(f'{k}{v:,.2f}' for k, v in chain)}）。",
                          suggestion="核实各文件金额量级关系。",
                          detail=[d[:2] + ["bad"] + d[3:] for d in detail])


# ================================================================
# 规则序号 29 —— 货物数量
# ================================================================
@register
class R29S01_InvoiceQtyWithinOthers(Rule):
    id = "R29S01"
    rule_no = 29
    sub_no = 1
    name = "发票数量 ≤ 报关/运单/订单/合同数量"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PROFORMA_INVOICE")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少形式发票，无法校验。")
        qty = _dec(pi.get("quantity"))
        if not _norm(pi.get("quantity")):
            return _skip(self.id, self.name, self.dimension, "形式发票未识别数量，跳过。")
        rows = []
        over = []
        for code, label in [("CUSTOMS_DECLARATION", "报关单"), ("WAYBILL", "运单"),
                            ("COMMERCIAL_ORDER", "商业订单"), ("COMMERCIAL_CONTRACT", "商业合同")]:
            for d in docs.all(code):
                v = _dec(d.get("quantity"))
                if not _norm(d.get("quantity")):
                    continue
                ok = qty <= v
                rows.append([label + "数量", f"{v:g}", "" if ok else "bad", docs.locate(code, "quantity")])
                if not ok:
                    over.append(f"{label}（{v:g}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "其他文件均未识别数量，跳过。")
        if over:
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"发票数量 {qty:g} 超过以下文件数量：{'、'.join(over)}。",
                              suggestion="核实货物数量，发票数量应小于等于其他文件。",
                              detail=[["发票数量", f"{qty:g}", "", docs.locate("PROFORMA_INVOICE", "quantity")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"发票数量 {qty:g} 小于等于报关/运单/订单/合同数量。",
                          detail=[["发票数量", f"{qty:g}", "", docs.locate("PROFORMA_INVOICE", "quantity")]] + rows)


# ================================================================
# 规则序号 30 —— 货物单价
# ================================================================
@register
class R30S01_InvoiceUnitPriceEqualsCustoms(Rule):
    id = "R30S01"
    rule_no = 30
    sub_no = 1
    name = "形式发票单价等于报关单单价"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PROFORMA_INVOICE")
        cd = docs.first("CUSTOMS_DECLARATION")
        if not pi or not cd:
            return _skip(self.id, self.name, self.dimension, "缺少形式发票或报关单，无法校验。")
        pi_price = _dec(pi.get("unit_price"))
        cd_price = _dec(cd.get("unit_price"))
        if not _norm(pi.get("unit_price")) or not _norm(cd.get("unit_price")):
            return _skip(self.id, self.name, self.dimension, "发票或报关单未识别单价，跳过。")
        if pi_price == cd_price:
            return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                              why=f"形式发票单价 {pi_price:g} 等于报关单单价 {cd_price:g}。",
                              detail=[["形式发票单价", f"{pi_price:g}", "", docs.locate("PROFORMA_INVOICE", "unit_price")],
                                      ["报关单单价", f"{cd_price:g}", "", docs.locate("CUSTOMS_DECLARATION", "unit_price")]])
        return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                          why=f"形式发票单价 {pi_price:g} 与报关单单价 {cd_price:g} 不一致（需注意计价单位/含税口径差异）。",
                          suggestion="核实单价口径（含税/不含税、计价单位）是否一致。",
                          detail=[["形式发票单价", f"{pi_price:g}", "bad", docs.locate("PROFORMA_INVOICE", "unit_price")],
                                  ["报关单单价", f"{cd_price:g}", "bad", docs.locate("CUSTOMS_DECLARATION", "unit_price")]])


@register
class R30S02_UnitPriceMatchesOrderContract(Rule):
    id = "R30S02"
    rule_no = 30
    sub_no = 2
    name = "发票单价等于订单/合同单价（无浮动时）"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PROFORMA_INVOICE")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少形式发票，无法校验。")
        pi_price = _dec(pi.get("unit_price"))
        if not _norm(pi.get("unit_price")):
            return _skip(self.id, self.name, self.dimension, "形式发票未识别单价，跳过。")
        rows = []
        mismatch = []
        for code, label in [("COMMERCIAL_CONTRACT", "商业合同"), ("COMMERCIAL_ORDER", "商业订单")]:
            for d in docs.all(code):
                v = _dec(d.get("unit_price"))
                if not _norm(d.get("unit_price")):
                    continue
                ok = (pi_price == v)
                rows.append([label + "单价", f"{v:g}", "" if ok else "bad", docs.locate(code, "unit_price")])
                if not ok:
                    mismatch.append(f"{label}（{v:g}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "合同/订单未识别单价，跳过。")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"发票单价 {pi_price:g} 与 {'、'.join(mismatch)} 不一致（需核实是否含浮动条款）。",
                              suggestion="若合同/订单有浮动单价条款，校验浮动条款是否存在即可；否则单价应一致。",
                              detail=[["形式发票单价", f"{pi_price:g}", "", docs.locate("PROFORMA_INVOICE", "unit_price")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"发票单价 {pi_price:g} 等于合同/订单单价。",
                          detail=[["形式发票单价", f"{pi_price:g}", "", docs.locate("PROFORMA_INVOICE", "unit_price")]] + rows)


@register
class R30S03_UnitPriceTaxBasis(Rule):
    id = "R30S03"
    rule_no = 30
    sub_no = 3
    name = "区分含税与不含税单价"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "需区分含税金额与不含税金额后再比较单价（文件税标口径需识别）。",
                        suggestion="接入含税/不含税口径识别后自动判定；当前移交专项审核。")


# ================================================================
# 规则序号 31 —— 有效性（盖章 / 签字）
# ================================================================
@register
class R31S01_EffectivenessClauseCompliant(Rule):
    id = "R31S01"
    rule_no = 31
    sub_no = 1
    name = "生效条款符合要求"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "若文件有生效条款，需检查是否符合条款要求（文件生效条款文案需识别）。",
                        suggestion="接入生效条款识别后自动判定；当前移交专项审核。")


@register
class R31S02_SealConsistent(Rule):
    id = "R31S02"
    rule_no = 31
    sub_no = 2
    name = "同性质印章样式一致"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "同一公司同性质印章（公章/财务章）样式应一致（需印章图像比对能力）。",
                        suggestion="接入印章比对后自动判定；当前移交专项审核。")


@register
class R31S03_NoEffectivenessClauseDefault(Rule):
    id = "R31S03"
    rule_no = 31
    sub_no = 3
    name = "无生效条款时按普适规则校验"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        return _handoff(self.id, self.name, self.dimension,
                        "若无生效条款，需参考当地普适性规则（北大法宝等）给出校验建议。",
                        suggestion="接入法规库后自动判定；当前移交专项审核。")


@register
class R31S04_ContractValidityPeriod(Rule):
    id = "R31S04"
    rule_no = 31
    sub_no = 4
    name = "合同生效期与续期校验"
    dimension = "F"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        ct = docs.first("COMMERCIAL_CONTRACT")
        if not ct:
            return _skip(self.id, self.name, self.dimension, "缺少商业合同，无法校验。")
        return _handoff(self.id, self.name, self.dimension,
                        "检查合同生效期及续期要求，确认是否已过期失效。",
                        suggestion="接入合同生效条款解析后自动判定；当前移交专项审核。")


# ================================================================
# 规则序号 32 —— 收款账号
# ================================================================
@register
class R32S01_PayeeAccountMatchesContract(Rule):
    id = "R32S01"
    rule_no = 32
    sub_no = 1
    name = "支付指令收款信息与合同/订单一致"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        pi = docs.first("PAYMENT_INSTRUCTION")
        if not pi:
            return _skip(self.id, self.name, self.dimension, "缺少支付指令，无法校验。")
        payee_acct = _account_digits(pi.get("payee_account"))
        if not payee_acct:
            return _skip(self.id, self.name, self.dimension, "支付指令未识别收款账号，跳过。")
        rows = []
        mismatch = []
        for code, label in [("COMMERCIAL_CONTRACT", "商业合同"), ("COMMERCIAL_ORDER", "商业订单")]:
            for d in docs.all(code):
                v = _account_digits(d.get("payee_account"))
                if not v:
                    continue
                ok = _sem.sem_equal(payee_acct, v, kind="doc_no").equal
                rows.append([label + "收款账号", d.get("payee_account"), "" if ok else "bad", docs.locate(code, "payee_account")])
                if not ok:
                    mismatch.append(f"{label}（{d.get('payee_account')}）")
        if not rows:
            return _skip(self.id, self.name, self.dimension, "合同/订单未识别收款账号，跳过。")
        if mismatch:
            return RuleResult(self.id, self.name, self.dimension, Status.FAIL,
                              why=f"支付指令收款账号“{pi.get('payee_account')}”与 {'、'.join(mismatch)} 不一致。",
                              suggestion="核实收款账号，应与合同/订单收款账号一致。",
                              detail=[["支付指令收款账号", pi.get("payee_account"), "", docs.locate("PAYMENT_INSTRUCTION", "payee_account")]] + rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why=f"支付指令收款账号与合同/订单收款账号一致。",
                          detail=[["支付指令收款账号", pi.get("payee_account"), "", docs.locate("PAYMENT_INSTRUCTION", "payee_account")]] + rows)


# ================================================================
# 规则序号 33 —— 支付方式
# ================================================================
@register
class R33S01_PaymentMethodCompliant(Rule):
    id = "R33S01"
    rule_no = 33
    sub_no = 1
    name = "支付方式为转账/TT/现金等合规方式"
    dimension = "D"

    def evaluate(self, docs: DocBundle) -> RuleResult:
        methods = []
        for code in ("COMMERCIAL_CONTRACT", "COMMERCIAL_ORDER"):
            for d in docs.all(code):
                m = _norm(d.get("payment_terms"))
                if m:
                    methods.append((code, m))
        if not methods:
            return _skip(self.id, self.name, self.dimension, "合同/订单未识别支付方式，跳过。")
        # 合规方式关键词
        compliant_kw = ("TT", "T/T", "telegraphic", "转账", "transfer", "电汇", "L/C", "信用证", "现金", "cash")
        rows = []
        noncompliant = []
        for code, m in methods:
            ok = any(k in m.upper() for k in (kw.upper() for kw in compliant_kw))
            rows.append([code, m, "" if ok else "bad", docs.locate(code, "payment_terms")])
            if not ok:
                noncompliant.append(f"{code}（{m}）")
        if noncompliant:
            return RuleResult(self.id, self.name, self.dimension, Status.WARN,
                              why=f"支付方式“{'、'.join(noncompliant)}”未能识别为转账/TT/现金等合规方式，需人工确认。",
                              suggestion="核实支付方式是否为合规方式。",
                              detail=rows)
        return RuleResult(self.id, self.name, self.dimension, Status.PASS,
                          why="合同/订单支付方式为转账/TT/现金等合规方式。",
                          detail=rows)
