"""中英文语义等价比较模块。

目标：规则引擎中所有「跨文件字段一致性」比较不再做裸字符串 `==` / `in`，
而是走语义等价判断，支持中英文、同义改写、简称/全称、繁简、标点/空白差异。

实现分两层（用户选定：两者结合）：
1. 词典/归一化兜底（deterministic，快、可离线、可解释）：
   - 全角/半角、繁简、标点、空白、大小写归一
   - 公司名/机构名标准化（去除 LLC/有限公司/Inc/Co 等法律实体后缀差异）
   - 币种、国别、日期、数字的中英文映射
   - 简称/全称、别名表
   - 用途类别归一（见 purpose.py）
2. LLM 增强（词典命中不了时，批量调 assistant-runtime 的百炼模型）：
   - 理解真正的同义改写（如「采购原材料」vs「购买生产物资」）
   - 结果带 confidence + method 标记，便于审计

设计约束：
- 规则引擎是同步遍历执行 86 条规则的，LLM 增强必须可批量、可降级，
  不能因为外部调用失败或超时而让整个审核崩掉。
- 所有 LLM 判定都可降级为「未定/needs_review」，绝不静默当作相等。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

# ================================================================
# 1. 词典/归一化兜底
# ================================================================

# 法律实体后缀（中英文），比较公司名时先剥离，避免
# "ABC 贸易有限公司" vs "ABC TRADING CO., LTD." 被判不一致
_ENTITY_SUFFIX_ZH = (
    "股份有限公司", "有限责任公司", "有限公司", "股份公司",
    "公司", "集团", "集团有限公司", "股份", "有限公司",
)
_ENTITY_SUFFIX_EN = (
    "CO., LTD.", "CO.,LTD", "CO LTD", "CO. LTD", "CO,LTD",
    "LTD.", "LTD", "LIMITED", "INC.", "INC", "CORP.", "CORP",
    "CORPORATION", "LLC", "L.L.C", "PLC", "B.V.", "GMBH",
    "PTE. LTD.", "PTE LTD", "SDN. BHD.", "S.A.", "S.A", "S.P.A.",
)

# 公司名里的通用修饰词（去除后更聚焦于核心名）
_COMPANY_NOISE = ("集团", "控股", "国际", "中国", "香港", "澳门", "台湾", "上海", "北京",
                  "深圳", "广州", "天津", "重庆", "江苏", "浙江", "广东")

# 公司名中英文「业务性质词」映射（贸易/Trading、进出口/Import&Export 等）
# 用于把中英文同义的公司类型词归一，使「ABC贸易有限公司」能与「ABC Trading Co.」匹配
_COMPANY_BIZ_WORDS = {
    "贸易": "TRADING", "TRADING": "TRADING", "商贸": "TRADING",
    "进出口": "IMPORTEXPORT", "进出口贸易": "IMPORTEXPORT",
    "IMPORT": "IMPORTEXPORT", "EXPORT": "IMPORTEXPORT",
    "投资": "INVESTMENT", "INVESTMENT": "INVESTMENT",
    "科技": "TECHNOLOGY", "TECHNOLOGY": "TECHNOLOGY", "TECH": "TECHNOLOGY",
    "电子": "ELECTRONICS", "ELECTRONICS": "ELECTRONICS",
    "实业": "INDUSTRIAL", "INDUSTRIAL": "INDUSTRIAL",
    "物流": "LOGISTICS", "LOGISTICS": "LOGISTICS",
    "咨询": "CONSULTING", "CONSULTING": "CONSULTING",
    "发展": "DEVELOPMENT", "DEVELOPMENT": "DEVELOPMENT",
    "制造": "MANUFACTURING", "MANUFACTURING": "MANUFACTURING",
    "服饰": "APPAREL", "APPAREL": "APPAREL", "服装": "APPAREL",
    "食品": "FOOD", "FOOD": "FOOD",
    "化工": "CHEMICAL", "CHEMICAL": "CHEMICAL",
    "医药": "PHARMACEUTICAL", "PHARMACEUTICAL": "PHARMACEUTICAL", "制药": "PHARMACEUTICAL",
}


def _biz_word_map(s: str) -> str:
    """把公司名里的中英文业务性质词统一映射为规范 token（用 ▓ 包裹避免误合并）。"""
    for zh, norm in _COMPANY_BIZ_WORDS.items():
        if zh in s:
            s = s.replace(zh, f"<{norm}>")
    return s


def _strip_entity_suffix(s: str) -> str:
    """剥离中英文法律实体后缀，返回核心名（大写、去空白）。"""
    t = s.upper()
    # 英文后缀
    for suf in sorted(_ENTITY_SUFFIX_EN, key=len, reverse=True):
        if t.endswith(suf):
            t = t[: -len(suf)]
            break
    # 中文后缀
    for suf in sorted(_ENTITY_SUFFIX_ZH, key=len, reverse=True):
        if t.endswith(suf):
            t = t[: -len(suf)]
            break
    return re.sub(r"[^0-9A-Z\u4e00-\u9fff]", "", t)


def normalize_text(s) -> str:
    """基础文本归一：去空白/标点/大小写，全角转半角，繁转简。

    用于账号、编号、日期、币种代码等「应当严格一致」的字段。
    """
    if s is None:
        return ""
    t = str(s)
    # 全角 -> 半角
    t = unicodedata.normalize("NFKC", t)
    # 去所有空白与常见分隔标点
    t = re.sub(r"[\s\-—–_/\\.,，。:：;；'\"‘’“”()（）\[\]【】]+", "", t)
    return t.upper()


def normalize_name(s) -> str:
    """公司/机构名归一：剥离法律实体后缀 + 中英文业务词映射 + 去标点空白。

    比 normalize_text 更适合「名称一致性」比较——容忍
    "ABC Trading Co., Ltd." vs "abc 贸易有限公司" 这类中英文同义/后缀差异。
    """
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).upper()
    t = _strip_entity_suffix(t)
    # 中英文业务性质词映射（贸易↔Trading 等）
    t = _biz_word_map(t)
    # 去掉映射标记符号，只保留规范 token 与核心字符
    t = re.sub(r"[<>]", "", t)
    return t


# 单据编号的前导类型码：2~4 位纯字母，如 AB-、XY-、PI-、CT-
_DOC_NO_PREFIX = re.compile(r"^[A-Z]{2,4}$")


def doc_no_core(s) -> str:
    """单据编号核心段：剥掉前导单据类型码后，去分隔符转大写。

    同一份合同/订单在不同单据上常带各自的单据类型前缀，
    如商业合同「AB-CDEF2025-OCT 28」与报关单「XY-CDEF2025-OCT28」
    核心流水段都是 CDEF2025-OCT28，业务上视为同一编号。
    """
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).upper().strip()
    parts = [p for p in re.split(r"[-—–_\s/\\.]+", t) if p]
    if len(parts) >= 2 and _DOC_NO_PREFIX.match(parts[0]):
        parts = parts[1:]
    return re.sub(r"[^0-9A-Z]", "", "".join(parts))


# 币种中英文映射（扩充原 _currency）
_CURRENCY_MAP = {
    "RMB": "CNY", "人民币": "CNY", "人民币元": "CNY", "CNH": "CNY", "CNY": "CNY",
    "元": "CNY",
    "USD": "USD", "美元": "USD", "美金": "USD", "美圆": "USD",
    "EUR": "EUR", "欧元": "EUR",
    "GBP": "GBP", "英镑": "GBP", "英磅": "GBP",
    "HKD": "HKD", "港币": "HKD", "港元": "HKD", "香港元": "HKD",
    "JPY": "JPY", "日元": "JPY", "日圆": "JPY",
    "MOP": "MOP", "澳门元": "MOP", "澳元": "AUD", "AUD": "AUD",
    "SGD": "SGD", "新元": "SGD", "新加坡元": "SGD",
    "CAD": "CAD", "加元": "CAD", "加拿大元": "CAD",
    "CHF": "CHF", "瑞士法郎": "CHF", "法郎": "CHF",
    "KRW": "KRW", "韩元": "KRW", "韩币": "KRW",
    "THB": "THB", "泰铢": "THB",
    "MYR": "MYR", "马币": "MYR", "林吉特": "MYR",
}


def normalize_currency(s) -> str:
    if s is None:
        return ""
    t = normalize_text(s)
    # 精确匹配优先
    if t in _CURRENCY_MAP:
        return _CURRENCY_MAP[t]
    # 前缀匹配（如 "USD 100" -> USD）
    for key in sorted(_CURRENCY_MAP, key=len, reverse=True):
        k = normalize_text(key)
        if t.startswith(k):
            return _CURRENCY_MAP[key]
    return t


# 国别中英文映射（常见贸易国）
_COUNTRY_MAP = {
    "中国": "CN", "中国香港": "HK", "香港": "HK", "中国澳门": "MO", "澳门": "MO",
    "中国台湾": "TW", "台湾": "TW",
    "美国": "US", "美利坚合众国": "US", "英国": "GB", "德国": "DE", "法国": "FR",
    "日本": "JP", "韩国": "KR", "新加坡": "SG", "马来西亚": "MY", "泰国": "TH",
    "越南": "VN", "印度": "IN", "印度尼西亚": "ID", "菲律宾": "PH", "澳大利亚": "AU",
    "加拿大": "CA", "意大利": "IT", "西班牙": "ES", "荷兰": "NL", "瑞士": "CH",
    "俄罗斯": "RU", "巴西": "BR", "墨西哥": "MX", "阿联酋": "AE", "沙特阿拉伯": "SA",
    "CHINA": "CN", "HONG KONG": "HK", "HONGKONG": "HK", "HK SAR": "HK",
    "UNITED STATES": "US", "USA": "US", "UNITED KINGDOM": "GB", "UK": "GB",
    "GERMANY": "DE", "FRANCE": "FR", "JAPAN": "JP", "KOREA": "KR",
    "SINGAPORE": "SG", "MALAYSIA": "MY", "THAILAND": "TH", "VIETNAM": "VN",
    "INDIA": "IN", "INDONESIA": "ID", "AUSTRALIA": "AU", "CANADA": "CA",
}


def normalize_country(s) -> str:
    if s is None:
        return ""
    t = normalize_text(s)
    if t in _COUNTRY_MAP:
        return _COUNTRY_MAP[t]
    # 去掉 "THE" / "共和国" 等再试一次
    t2 = re.sub(r"^(THE|REPUBLIC OF|PEOPLE'S REPUBLIC OF|P.R.C|PRC)\s*", "", t)
    if t2 in _COUNTRY_MAP:
        return _COUNTRY_MAP[t2]
    return t


# 中文数字 -> 阿拉伯数字（用于金额/数量/日期语义）
_CN_NUM = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000, "亿": 100000000}


def cn_to_arabic(s: str) -> str:
    """把中文数字转阿拉伯数字（仅处理整数），无法转换则原样返回。"""
    if not s:
        return s
    if not re.search(r"[零〇一二两三四五六七八九十百千万亿]", s):
        return s
    total = 0
    section = 0
    number = 0
    for ch in s:
        if ch in _CN_NUM:
            number = _CN_NUM[ch]
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            if unit >= 10000:
                section = (section + number) * unit
                total += section
                section = 0
            else:
                section += (number or 1) * unit
            number = 0
    return str(total + section + number)


@dataclass
class SemResult:
    """语义等价判定结果。"""
    equal: bool
    confidence: float  # 0~1
    method: str  # "exact" | "normalized" | "dictionary" | "llm" | "unknown"
    detail: str = ""

    @property
    def deterministic(self) -> bool:
        return self.method != "llm"

    def is_sure(self) -> bool:
        """确定性相等（非 LLM 猜测）。"""
        return self.equal and self.deterministic


# ================================================================
# 2. 词典兜底判定
# ================================================================
def _dictionary_equal(a: str, b: str, *, kind: str = "text") -> SemResult | None:
    """尝试用确定性词典/归一化判断 a、b 是否语义等价。

    返回 SemResult（确定判定）或 None（词典无法判定，需 LLM 增强）。
    """
    if a == "" or b == "":
        return None

    if kind == "currency":
        ca, cb = normalize_currency(a), normalize_currency(b)
        if ca == cb:
            return SemResult(True, 1.0, "dictionary", f"币种归一 {a}↔{b}→{ca}")
        return SemResult(False, 0.95, "dictionary", f"币种不同 {ca} vs {cb}")

    if kind == "country":
        ca, cb = normalize_country(a), normalize_country(b)
        if ca == cb:
            return SemResult(True, 1.0, "dictionary", f"国别归一 {a}↔{b}→{ca}")
        return SemResult(False, 0.9, "dictionary", f"国别不同 {ca} vs {cb}")

    if kind == "doc_no":
        # 单据编号：只做确定性比较，不交给模型猜（编号错一位就是另一份单据）。
        # 1) 全串归一后一致（容忍空格/连字符/大小写差异）
        na, nb = normalize_text(a), normalize_text(b)
        if na and na == nb:
            return SemResult(True, 1.0, "normalized", "编号归一一致")
        # 2) 互为包含（一方是另一方的完整编号段）
        if len(na) >= 4 and len(nb) >= 4 and (na in nb or nb in na):
            return SemResult(True, 0.9, "normalized", "编号互为包含")
        # 3) 仅前导单据类型码不同，核心流水段一致
        ca, cb = doc_no_core(a), doc_no_core(b)
        if ca and ca == cb and len(ca) >= 6:
            return SemResult(True, 0.85, "dictionary",
                             f"核心编号段一致，仅单据类型前缀不同：{ca}")
        return SemResult(False, 0.9, "normalized", f"编号不同 {na} vs {nb}")

    if kind == "account":
        # 账号只比较数字（容忍连字符/空格格式差异）
        da = re.sub(r"[^0-9]", "", a)
        db = re.sub(r"[^0-9]", "", b)
        if da and db and da == db:
            return SemResult(True, 1.0, "normalized", f"账号数字一致 {da}")
        if da and db and da != db:
            return SemResult(False, 0.98, "normalized", f"账号数字不同 {da} vs {db}")
        return None

    if kind == "number":
        # 数字：中文数字转阿拉伯后再比
        na = cn_to_arabic(normalize_text(a))
        nb = cn_to_arabic(normalize_text(b))
        if na and nb and na == nb:
            return SemResult(True, 1.0, "dictionary", f"数字一致 {na}")
        return None

    if kind == "name":
        # 公司名：剥离实体后缀 + 归一后比较
        na, nb = normalize_name(a), normalize_name(b)
        if na and nb:
            if na == nb:
                return SemResult(True, 1.0, "normalized", f"名称归一一致")
            # 一方是另一方核心名的包含（简称 vs 全称）
            if len(na) >= 3 and len(nb) >= 3 and (na in nb or nb in na):
                return SemResult(True, 0.85, "normalized", "名称互为包含（简称/全称）")
            return None  # 名称差异明显，交给 LLM 研判
        return None

    if kind == "purpose":
        # 用途：先看是否包含；否则按用途类别归类比较（"采购原材料"vs"采购货款"→同属采购类）
        if normalize_text(a) in normalize_text(b) or normalize_text(b) in normalize_text(a):
            return SemResult(True, 0.7, "normalized", "用途互为包含")
        try:
            from . import purpose as _p
            ca = _p.classify_purpose(a)
            cb = _p.classify_purpose(b)
            # 双方都能归类且类别一致（且不是 other）→ 视为同类型用途
            if ca[1] == "dictionary" and cb[1] == "dictionary" and ca[0] == cb[0] and ca[0] != "other":
                return SemResult(True, 0.8, "dictionary", f"用途同属类别 {ca[0]}")
        except Exception:
            pass
        return None  # 用途语义交给 LLM 研判

    if kind == "goods":
        # 标的：词序颠倒/部分词差异（"钢材采购"vs"采购钢材"）
        if normalize_text(a) == normalize_text(b):
            return SemResult(True, 1.0, "normalized", "标的归一一致")
        # 词集合交集：去掉数字/单位后，比较非空词集合的 Jaccard 相似度
        wa = set(re.findall(r"[\u4e00-\u9fffA-Za-z]{2,}", a))
        wb = set(re.findall(r"[\u4e00-\u9fffA-Za-z]{2,}", b))
        if wa and wb:
            inter = wa & wb
            union = wa | wb
            jaccard = len(inter) / len(union) if union else 0
            if jaccard >= 0.6:
                return SemResult(True, 0.75, "dictionary", f"标的高重合(词集合重合 {jaccard:.0%})")
        if normalize_text(a) in normalize_text(b) or normalize_text(b) in normalize_text(a):
            return SemResult(True, 0.7, "normalized", "标的互为包含")
        return None  # 标的语义交给 LLM 研判

    # 默认 text：严格归一 + 包含判断
    na, nb = normalize_text(a), normalize_text(b)
    if na and nb:
        if na == nb:
            return SemResult(True, 1.0, "normalized", "文本归一一致")
        if len(na) >= 2 and len(nb) >= 2 and (na in nb or nb in na):
            return SemResult(True, 0.7, "normalized", "文本互为包含")
        return SemResult(False, 0.6, "normalized", "文本字面无交集")
    return None


# ================================================================
# 3. LLM 增强（批量）
# ================================================================
class SemanticLLM:
    """语义判断的 LLM 增强：批量提交，一次性返回，可降级。

    通过 assistant-runtime 的 run_business_analysis(operation="semantic_match")
    批量判断多组字段是否语义等价。调用失败/超时/未配置时静默降级为 unknown。
    """

    def __init__(self, enabled: bool = True):
        self.enabled = enabled

    def match_many(self, pairs: list[tuple[str, str, str]]) -> dict[int, SemResult]:
        """批量判断 pairs = [(a, b, kind), ...]，返回 {idx: SemResult}。

        kind 提示比较语义：name(公司名)/purpose(用途)/goods(标的)/country(国别)/text(通用)。
        未启用或调用失败时返回空 dict（调用方自行降级为 unknown）。
        """
        if not self.enabled or not pairs:
            return {}
        items = [
            {"id": f"s{i}", "a": a, "b": b, "kind": kind}
            for i, (a, b, kind) in enumerate(pairs)
        ]
        try:
            from ..assistant_business import run_business_analysis
            result = run_business_analysis("semantic_match", {"items": items})
        except Exception:
            return {}  # 任何失败都降级，不让审核崩掉

        out: dict[int, SemResult] = {}
        for item in result.get("items") or []:
            try:
                idx = int(str(item.get("id", "")).lstrip("s"))
            except ValueError:
                continue
            equal = item.get("equal")
            if not isinstance(equal, bool):
                continue
            conf = item.get("confidence")
            try:
                conf = float(conf) if conf is not None else 0.7
            except (TypeError, ValueError):
                conf = 0.7
            out[idx] = SemResult(
                equal, min(max(conf, 0.0), 1.0), "llm",
                str(item.get("reason") or "")[:200],
            )
        return out


# 全局单例（进程内缓存）
_semantic_llm: SemanticLLM | None = None


def get_semantic_llm() -> SemanticLLM:
    global _semantic_llm
    if _semantic_llm is None:
        _semantic_llm = SemanticLLM(enabled=True)
    return _semantic_llm


# ================================================================
# 4. 统一入口
# ================================================================
def sem_equal(a, b, *, kind: str = "text", use_llm: bool = True) -> SemResult:
    """中英文语义等价比较统一入口。

    返回 SemResult(equal, confidence, method, detail)。
    词典命中不了且 use_llm=True 时，尝试 LLM 增强（单个同步调用）。
    """
    if a is None or b is None:
        return SemResult(False, 0.0, "unknown", "存在空值")
    sa, sb = str(a).strip(), str(b).strip()
    if sa == "" or sb == "":
        return SemResult(False, 0.0, "unknown", "存在空值")

    # 先快速精确匹配
    if sa == sb:
        return SemResult(True, 1.0, "exact", "完全一致")

    # 词典/归一化兜底
    det = _dictionary_equal(sa, sb, kind=kind)
    if det is not None:
        return det

    # LLM 增强
    if use_llm:
        got = get_semantic_llm().match_many([(sa, sb, kind)])
        if 0 in got:
            return got[0]

    return SemResult(False, 0.0, "unknown", "词典与模型均无法判定")


def sem_equal_many(pairs: list[tuple[str, str, str]], *, use_llm: bool = True) -> list[SemResult]:
    """批量语义等价比较（先词典，词典未决的集中走一次 LLM 批量）。

    返回与 pairs 等长的 SemResult 列表。
    """
    results: list[SemResult] = [None] * len(pairs)  # type: ignore[list-item]
    pending: list[int] = []
    for i, (a, b, kind) in enumerate(pairs):
        if a is None or b is None:
            results[i] = SemResult(False, 0.0, "unknown", "存在空值")
            continue
        sa, sb = str(a).strip(), str(b).strip()
        if sa == "" or sb == "":
            results[i] = SemResult(False, 0.0, "unknown", "存在空值")
            continue
        if sa == sb:
            results[i] = SemResult(True, 1.0, "exact", "完全一致")
            continue
        det = _dictionary_equal(sa, sb, kind=kind)
        if det is not None:
            results[i] = det
        else:
            pending.append(i)

    if pending and use_llm:
        got = get_semantic_llm().match_many([(pairs[i][0], pairs[i][1], pairs[i][2]) for i in pending])
        for local_idx, i in enumerate(pending):
            if local_idx in got:
                results[i] = got[local_idx]
            else:
                results[i] = SemResult(False, 0.0, "unknown", "词典与模型均无法判定")

    return results
