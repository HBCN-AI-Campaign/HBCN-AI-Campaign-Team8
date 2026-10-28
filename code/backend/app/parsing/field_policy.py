"""字段采信策略：哪些字段可以由模型直接落表，哪些必须人工确认。

背景（肖瑶 2026-10-28 定的口径）：
几乎每个字段都要人工点一遍太费事。日期、币种、金额、数量、账号、单据编号这类
**格式可校验**的基础值，只要模型给出、且原文里能核实，就应该直接成为工作值，
人仍然可以改；真正需要人判断的（法律主体、勾选项、条款、明细表）才留待人工确认。

分档原则：
- AUTO      基础字段：值本身有确定格式（日期/币种/数字/账号/编号），错了也容易被
            下游规则或跨单据比对发现，人工复核的边际价值低。
- REVIEW    复杂字段：需要读懂条款、判断多个主体、看勾选痕迹，或值是一整段话。

耐受的瑕疵（这些不再拦基础字段落表）：
- EVIDENCE_BBOX_MISSING    坐标缺失（值仍然有原文，只是画不出框）
- EVIDENCE_REBOUND         模型给的块不存在，但原文里已重新定位到
- EVIDENCE_SPANS_MULTIPLE_PAGES  同一值在多页重复出现
- GROUNDED_LOOSE / GROUNDED_SEGMENTS  原文为模糊/分段匹配（值仍对得上，只是定位不精确）

仍然拦截（说明"值本身可疑"，与字段档次无关）：
- VALUE_SOURCE_MISMATCH    识别值与原文不一致
- LABEL_TEXT_NOT_VALUE     取到的是表格提示语
- LOW_OCR_SCORE            识别分数偏低
- INVALID_EVIDENCE_COORDINATES  坐标非法
- RAW_VALUE_NOT_GROUNDED   原文里找不到这个值
- VISUAL_AMBIGUOUS / SELECTION_NOT_CONFIRMED  勾选状态存疑
"""

# data_type 属于这些的，默认就是基础字段
AUTO_DATA_TYPES = frozenset({"date", "currency_code", "money", "decimal", "unit", "account"})

# 文本类型但格式固定、可与别单交叉核对的基础字段
AUTO_TEXT_KEYS = frozenset({
    "contract_no",           # 合同号
    "order_no",              # 订单号
    "invoice_no",            # 发票号
    "proforma_invoice_no",   # 形式发票号
    "bill_of_lading_no",     # 提单号
    "payee_bank_code",       # 收款银行代号
})

# 即使 data_type 落在 AUTO_DATA_TYPES 里，也要人工确认的字段
FORCE_REVIEW_KEYS = frozenset({
    # 授信额度虽然格式确定，但它是全部核对规则的基准；错一个数字影响整条链，
    # 且只有一份 FOL 可参照，交叉发现的概率低。先留人工。
    "facility_amount",
    # 可提用币种常写成 "RMB or USD" 这类并列值，需要人选定
    "utilization_currency",
    # 允许币种是列表，多币种并列时需人确认范围
    "allowed_currencies",
})

# 明确纳入人工确认的复杂字段（写在这里是为了让规则可读，逻辑上不是必需的）
REVIEW_KEYS = frozenset({
    "borrower",            # 法律主体，多主体/封面客户名不可混用
    "lender_branch",       # 常被整句条款污染，需收窄到分行名
    "facility",            # 授信品种措辞长，需判断
    "term",                # 期限条款
    "purpose",             # 用途条款/附言
    "payment_terms",       # 付款条款
    "amount_in_words",     # 大写金额，需与数字金额一致性核对
    "goods_or_service",    # 可能是多行描述
    "tranche",             # 拟使用授信段，需与 FOL 段对应
    "interest_rate",       # 条款引用 + 看图
    "line_items",          # 表格明细
    "tranches",            # 表格明细
})

# 与字段档次无关的硬缺陷：出现任何一条都不自动采信
HARD_BLOCK_ISSUES = frozenset({
    "VALUE_SOURCE_MISMATCH",
    "LABEL_TEXT_NOT_VALUE",
    "LOW_OCR_SCORE",
    "INVALID_EVIDENCE_COORDINATES",
    "RAW_VALUE_NOT_GROUNDED",
    "VISUAL_AMBIGUOUS",
    "SELECTION_NOT_CONFIRMED",
    "NOT_FOUND",
})

# 金额不再额外加严：只要原文里有这个值、并且没有被判成可疑（见 HARD_BLOCK_ISSUES），
# 模糊/分段匹配也采信——值与原文仍然对得上，只是定位不精确。定位问题在"原文位置"列
# 单独提示，不因此把值退回人工。
AUTO_ADOPTION_BASIS = "auto_basic_field"


def is_auto_field(spec: dict) -> bool:
    """该字段是否属于"可以直接落表"的基础字段。"""
    key = spec.get("key")
    if key in FORCE_REVIEW_KEYS or key in REVIEW_KEYS:
        return False
    if spec.get("visual") or spec.get("choices"):
        # 需要看像素判勾选、或在给定选项里选的字段，天然要人看
        return False
    if spec.get("data_type") == "rows":
        return False
    return key in AUTO_TEXT_KEYS or spec.get("data_type") in AUTO_DATA_TYPES


def auto_accept(spec: dict, candidate: dict) -> bool:
    """候选值是否可以不经人工确认直接成为工作值。"""
    if not is_auto_field(spec):
        return False
    return not (set(candidate.get("issues") or []) & HARD_BLOCK_ISSUES)


def policy_summary() -> dict:
    """给前端/文档用的策略说明（前端顶栏hover或排查时看）。"""
    return {
        "auto_data_types": sorted(AUTO_DATA_TYPES),
        "auto_text_keys": sorted(AUTO_TEXT_KEYS),
        "force_review_keys": sorted(FORCE_REVIEW_KEYS),
        "review_keys": sorted(REVIEW_KEYS),
        "hard_block_issues": sorted(HARD_BLOCK_ISSUES),
    }
