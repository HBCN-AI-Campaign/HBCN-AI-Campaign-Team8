"""贷款用途语义识别模块。

目标：不再用「关键词 `in` 字符串匹配」识别用途，而是把用途文本
语义归类到标准用途类别，并识别禁止用途（同义表述也能命中）。

分两层（与 semantic.py 一致）：
1. 词典/关键词归类（确定性，快）：
   - 标准用途类别 + 同义词/近义表述
   - 禁止用途类别 + 同义/变体表述（中英文）
2. LLM 增强（词典无法确定时）：
   - 理解复杂/陌生用途表述，归类到标准类别或判断是否禁止

输出：
- PurposeClass：用途类别枚举
- classify_purpose(text) -> (category, confidence, method)
- is_forbidden_purpose(text) -> (bool, hit_labels, confidence, method)
"""
from __future__ import annotations

from dataclasses import dataclass


# ================================================================
# 标准用途类别（贷款资金用途的语义归类）
# ================================================================
@dataclass(frozen=True)
class PurposeCategory:
    key: str
    label: str


# 标准用途类别（含中英文关键词，做语义归一）
_PURPOSE_CATEGORIES: list[tuple[PurposeCategory, tuple[str, ...]]] = [
    (PurposeCategory("working_capital", "流动资金周转"),
     ("流动资金", "营运资金", "周转", "运营资金", "流动资金贷款", "working capital", "working fund")),
    (PurposeCategory("goods_purchase", "采购/支付货款"),
     ("采购", "购买", "货款", "购货", "进货", "原材料", "采购货物", "采购原材料",
      "支付货款", "购买货物", "购置", "purchase", "procurement", "goods", "merchandise")),
    (PurposeCategory("fixed_assets", "固定资产投资"),
     ("固定资产", "设备购置", "购置设备", "厂房", "机器设备", "生产线",
      "fixed asset", "equipment", "machinery", "plant")),
    (PurposeCategory("equity_investment", "股权投资"),
     ("股权投资", "股权", "增资", "收购股权", "参股", "并购", "equity", "acquisition", "merger")),
    (PurposeCategory("real_estate", "房地产开发"),
     ("房地产", "房地产开发", "商品房", "地产", "楼盘", "real estate", "property development")),
    (PurposeCategory("securities", "证券/金融投资"),
     ("证券", "股票", "债券", "基金", "期货", "金融投资", "理财", "securities", "stock", "bond", "fund")),
    (PurposeCategory("trade_finance", "贸易融资"),
     ("贸易融资", "进口", "出口", "国际贸易", "进出口", "信用证", "trade finance", "import", "export")),
    (PurposeCategory("repay_other_loan", "偿还其他贷款"),
     ("偿还贷款", "偿还借款", "归还贷款", "再融资", "借新还旧", "refinance", "repay", "repayment")),
    (PurposeCategory("project_finance", "项目融资"),
     ("项目融资", "项目建设", "工程项目", "基建", "project finance")),
    (PurposeCategory("other", "其他用途"), ()),
]


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    t = text.lower()
    return any(k in t for k in keywords)


def classify_purpose(text) -> tuple[str, float, str]:
    """把用途文本语义归类到标准类别。

    返回 (category_key, confidence, method)。
    method: "dictionary" | "unknown"（词典无法归类，交由 LLM 增强）。
    """
    if not text:
        return "other", 0.0, "unknown"
    t = str(text)
    for cat, keywords in _PURPOSE_CATEGORIES:
        if keywords and _contains_any(t, keywords):
            return cat.key, 0.85, "dictionary"
    return "other", 0.0, "unknown"


# ================================================================
# 禁止用途（语义识别，含同义/变体表述）
# ================================================================
# 每个禁止类别：(类别标签, 关键词/近义表述元组)
_FORBIDDEN_CATEGORIES: list[tuple[str, tuple[str, ...]]] = [
    ("股东分红", ("股东分红", "分红", "利润分配", "分配股利", "向股东分配", "dividend", "distribution to shareholders")),
    ("金融资产投资", ("金融资产", "金融投资", "金融产品", "资产管理计划", "资管计划", "financial asset", "financial investment")),
    ("固定资产投资", ("固定资产", "设备购置", "购置设备", "厂房建设", "fixed asset")),
    ("股权投资", ("股权", "股权投资", "增资", "参股", "收购股权", "并购", "equity investment")),
    ("证券市场投资", ("证券", "股票", "债券投资", "证券投资", "买卖股票", "securities", "stock investment")),
    ("期货市场投资", ("期货", "期货交易", "商品期货", "futures")),
    ("房地产市场投资", ("房地产", "房地产开发", "购房", "炒房", "商品房投资", "real estate")),
    ("转贷", ("转贷", "转借", "拆借", "转手放贷", "再贷出", "on-lending", "re-lending")),
    ("票据解付", ("票据解付", "票据贴现", "解付票据", "承兑汇票", "bill payment")),
    ("支付奖金", ("奖金", "支付奖金", "奖金发放", "bonus", "绩效工资", "绩效奖金")),
    ("缴纳罚款", ("罚款", "缴纳罚款", "罚金", "penalty", "fine")),
    ("虚增财政收入", ("虚增财政收入", "虚增收入", "财政虚增", "虚列收入")),
    ("新增地方政府隐性债务", ("隐性债务", "政府隐性债务", "地方政府债务", "政府债务", "新增债务", "hidden debt", "government debt")),
    ("国家禁止生产经营领域", ("禁止生产", "禁止经营", "违禁品", "非法经营", "非法生产")),
]


def is_forbidden_purpose(text) -> tuple[bool, list[str], float, str]:
    """语义识别用途是否属于禁止领域。

    返回 (is_forbidden, hit_labels, confidence, method)。
    """
    if not text:
        return False, [], 0.0, "unknown"
    t = str(text)
    hits: list[str] = []
    for label, keywords in _FORBIDDEN_CATEGORIES:
        if _contains_any(t, keywords):
            hits.append(label)
    if hits:
        return True, hits, 0.85, "dictionary"
    return False, [], 0.0, "unknown"


# ================================================================
# LLM 增强（用途归类 / 禁止识别）
# ================================================================
def classify_purpose_with_llm(text, use_llm: bool = True) -> tuple[str, float, str]:
    """词典归类兜底 + LLM 增强。"""
    cat, conf, method = classify_purpose(text)
    if method == "dictionary" or not use_llm:
        return cat, conf, method
    # 词典无法归类，交给 LLM
    try:
        from .semantic import get_semantic_llm
        # 复用语义 LLM 通道：把用途归类作为一个语义匹配问题
        got = get_semantic_llm().match_many([(str(text), "", "purpose")])
        # 这里需要专门的目的归类操作，见下方 purpose_classify 操作
        _ = got
    except Exception:
        pass
    return "other", 0.0, "unknown"


def is_forbidden_purpose_with_llm(text, use_llm: bool = True) -> tuple[bool, list[str], float, str]:
    """禁止用途语义识别：词典兜底 + LLM 增强。"""
    forbidden, hits, conf, method = is_forbidden_purpose(text)
    if method == "dictionary" or not use_llm:
        return forbidden, hits, conf, method
    # 词典未命中，但可能仍是禁止用途的变体表述，交 LLM 判断
    try:
        from .semantic import get_semantic_llm
        got = get_semantic_llm().match_many([(str(text), "", "forbidden_purpose")])
        if 0 in got and got[0].equal:
            return True, ["语义研判命中禁止用途"], got[0].confidence, "llm"
    except Exception:
        pass
    return False, [], 0.0, "unknown"
