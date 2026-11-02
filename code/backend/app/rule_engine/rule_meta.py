"""规则展示元数据（集中维护，不侵入规则实现）。

为每条「可用简表展示」的规则声明：
  - short_name : 比对字段短名（= 字段1名字，如「提款币种」「放款账号」）
  - rule_text  : 极简比对规则说明（如「∈ 授信条款币种范围」）
  - doc1_type  : 比对/校验文件1 的 type_code
  - doc2_type  : 比对文件2 的 type_code；单方（格式/形式完整）规则此项为 None

登记范围：
  ✅ 双方比对（只比较两个单据，可用两列展示）
  ✅ 单方校验（单文件格式/形式完整，只有一列值，doc2_type=None）
  ❌ 多方（三方及以上链式/多单据汇总）——无法用双列展示，不登记、前端不展示

分组（前端）：
  - 双方规则：按 (doc1_type, doc2_type) 组合分 sheet，两列名用 TYPE_SHORT_CN
  - 单方规则：按 doc1_type 归到「单文件校验」sheet（一列值 + 比对规则）
"""

from __future__ import annotations

# 文件类型简短中文名（表头/列名/sheet 标题用）
TYPE_SHORT_CN: dict[str, str] = {
    "FACILITY_LETTER": "授信函/FOL",
    "DRAWDOWN_INSTRUCTION": "提款指令",
    "PAYMENT_INSTRUCTION": "支付指令",
    "COMMERCIAL_CONTRACT": "商业合同",
    "COMMERCIAL_ORDER": "商业订单",
    "WAYBILL": "运单",
    "CUSTOMS_DECLARATION": "报关单",
    "PROFORMA_INVOICE": "形式发票",
}

# ======================================================================
# 规则序号（明细规则表）元数据 —— 前端「智能审核」按规则序号合并展示
# ======================================================================
# 规则序号 -> (序号名称, 比对类别, 维度)
# 来源：明细规则&字段表（2026-10-30），共 33 个规则序号。
RULE_NO_META: dict[int, tuple[str, str, str]] = {
    1: ("日期", "核心授信比对", "A"),
    2: ("分支行", "核心授信比对", "A"),
    3: ("授信函日期", "核心授信比对", "A"),
    4: ("拟授信使用日（提款日）", "核心授信比对", "A"),
    5: ("授信段内容", "核心授信比对", "A"),
    6: ("授信内容", "核心授信比对", "A"),
    7: ("币种", "核心授信比对", "A"),
    8: ("金额", "核心授信比对", "A"),
    9: ("利息期", "核心授信比对", "A"),
    10: ("利率", "核心授信比对", "A"),
    11: ("到期日", "核心授信比对", "A"),
    12: ("贷款用途", "核心授信比对", "A"),
    13: ("贷款支付账号", "核心授信比对", "A"),
    14: ("支付方式", "核心授信比对", "A"),
    15: ("承诺内容", "核心授信比对", "A"),
    16: ("币种", "提款与支付比对", "B"),
    17: ("金额 / 金额大写", "提款与支付比对", "B"),
    18: ("支付账号", "提款与支付比对", "B"),
    19: ("汇款人名称", "授信与支付比对", "B"),
    20: ("合同号码 / 订单号", "支持性文件交叉校验", "C"),
    21: ("订单号", "支持性文件交叉校验", "C"),
    22: ("合同号码（报关）", "支持性文件交叉校验", "C"),
    23: ("提单号", "支持性文件交叉校验", "C"),
    24: ("采购 / 服务标的", "支持性文件交叉校验", "C"),
    25: ("日期 & 账期", "支持性文件交叉校验", "C"),
    26: ("销售方 / 收货方", "支持性文件交叉校验", "C"),
    27: ("贷款去向（国别）", "支持性文件交叉校验", "E"),
    28: ("金额", "支持性文件交叉校验", "C"),
    29: ("货物数量", "支持性文件交叉校验", "C"),
    30: ("货物单价", "支持性文件交叉校验", "C"),
    31: ("有效性（盖章 / 签字）", "支持性文件交叉校验", "F"),
    32: ("收款账号", "支持性文件交叉校验", "C"),
    33: ("支付方式", "支持性文件交叉校验", "C"),
}

# rule_id -> 规则序号（把现有规则归到明细规则表的序号下，前端按序号合并展示）
RULE_NO_OF_RULE: dict[str, int] = {
    # A 授信层
    "DRAWDOWN__DATE": 1,
    "DRAWDOWN_VS_FACILITY_LETTER__BRANCH": 2,
    "DRAWDOWN_VS_FACILITY_LETTER__FACILITY_LETTER_DATE": 3,
    "DRAWDOWN__DRAWDOWN_DATE": 4,
    "DRAWDOWN_VS_FACILITY_LETTER__TRANCHE": 5,
    "DRAWDOWN_VS_FACILITY_LETTER__FACILITY": 6,
    "DRAWDOWN_VS_FACILITY_LETTER__CURRENCY": 7,
    "DRAWDOWN_VS_FACILITY_LETTER__AMOUNT": 8,
    "DRAWDOWN_VS_FACILITY_LETTER__INTEREST_PERIOD": 9,
    "DRAWDOWN_VS_FACILITY_LETTER__INTEREST_RATE": 10,
    "DRAWDOWN_VS_FACILITY_LETTER__TENOR": 11,
    "DRAWDOWN_VS_FACILITY_LETTER__MATURITY_DATE": 11,
    "DRAWDOWN_VS_FACILITY_LETTER__PURPOSE": 12,
    "DRAWDOWN__PAYMENT_ACCOUNT": 13,
    "DRAWDOWN_VS_FACILITY_LETTER__DISBURSEMENT": 14,
    "DRAWDOWN__COMMITMENT_TEXT": 15,
    # B 资金拆分
    "DRAWDOWN_VS_PAYMENT__CURRENCY": 16,
    "DRAWDOWN_VS_PAYMENT__AMOUNT": 17,
    "PAYMENT__AMOUNT_IN_WORDS": 17,
    "DRAWDOWN_VS_PAYMENT__ACCOUNT": 18,
    "FACILITY_LETTER_VS_PAYMENT__REMITTER": 19,
    # C/E 贸易背景
    "SUPPORTING__CONTRACT_NO": 20,
    "SUPPORTING__BILL_OF_LADING_NO": 23,
    "SUPPORTING__GOODS_OR_SERVICE": 24,
    "SUPPORTING__PURPOSE_COVERAGE": 24,
    "SUPPORTING__GOODS_FOL_PURPOSE": 24,
    "COMPLIANCE__REGULATION": 24,
    "SUPPORTING__DATE_AND_TERM": 25,
    "SUPPORTING__SELLER": 26,
    "SUPPORTING__BUYER": 26,
    "COMPLIANCE__SANCTION_SCREENING": 27,
    "SUPPORTING__FUND_FLOW": 27,
    "SUPPORTING__AMOUNT": 28,
    "SUPPORTING__QUANTITY": 29,
    "SUPPORTING__UNIT_PRICE": 30,
    "SUPPORTING__VALIDITY": 31,
    "SUPPORTING__PAYEE_ACCOUNT": 32,
    "SUPPORTING__PAYMENT_METHOD": 33,
}


def get_rule_no(rule_id: str) -> int | None:
    """规则 id -> 规则序号；未登记返回 None。"""
    return RULE_NO_OF_RULE.get(rule_id)


def get_rule_no_meta(rule_no: int) -> dict | None:
    """规则序号 -> {name, category, dimension}；未登记返回 None。"""
    hit = RULE_NO_META.get(rule_no)
    if hit is None:
        return None
    name, category, dimension = hit
    return {"name": name, "category": category, "dimension": dimension}


# rule_id -> (short_name 比对字段, rule_text 比对规则, doc1_type, doc2_type|None)
# doc2_type=None 表示单方（格式/形式完整）校验。多方规则不登记（见文件末注释）。
_META: dict[str, tuple[str, str, str, str | None]] = {
    # ---- A 授信层：提款指令 vs 授信函(FOL)（双方）----
    "DRAWDOWN_VS_FACILITY_LETTER__CURRENCY": ("提款币种", "∈ 授信条款币种范围", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__AMOUNT": ("提款金额", "≤ 授信额度", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__BRANCH": ("提款分行", "= FOL 指定分行", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__TRANCHE": ("授信段", "存在于 FOL", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__PURPOSE": ("资金用途", "∈ FOL 允许用途", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__DISBURSEMENT": ("放款方式", "大额须受托支付", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN__DATE": ("申请书日期", "不早于 FOL 订立日", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__FACILITY_LETTER_DATE": ("引用授信函日期", "= FOL 订立/最新日", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__FACILITY": ("拟用授信内容", "与 FOL 一致", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__INTEREST_PERIOD": ("利息期", "∈ FOL 可选利息期", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__INTEREST_RATE": ("贷款利率", "必填且与 FOL 一致", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "DRAWDOWN_VS_FACILITY_LETTER__MATURITY_DATE": ("到期日", "期限 ≤ FOL 约定", "DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    # ---- B 资金拆分：提款/授信函 vs 支付指令（双方）----
    "FACILITY_LETTER_VS_PAYMENT__REMITTER": ("汇款人", "= 借款人", "FACILITY_LETTER", "PAYMENT_INSTRUCTION"),
    "DRAWDOWN_VS_PAYMENT__AMOUNT": ("支付加总", "≥ 提款金额", "DRAWDOWN_INSTRUCTION", "PAYMENT_INSTRUCTION"),
    "DRAWDOWN_VS_PAYMENT__ACCOUNT": ("放款账号", "= 支付收款账号", "DRAWDOWN_INSTRUCTION", "PAYMENT_INSTRUCTION"),
    # ---- C 贸易背景：双方可比的 ----
    "SUPPORTING__BILL_OF_LADING_NO": ("提单号", "运单 = 报关单", "WAYBILL", "CUSTOMS_DECLARATION"),
    "SUPPORTING__SELLER": ("卖方", "合同 = 发票", "COMMERCIAL_CONTRACT", "PROFORMA_INVOICE"),
    "SUPPORTING__BUYER": ("买方", "合同 = 借款人", "COMMERCIAL_CONTRACT", "FACILITY_LETTER"),
    "SUPPORTING__PAYEE_ACCOUNT": ("收款账号", "支付 = 合同约定", "PAYMENT_INSTRUCTION", "COMMERCIAL_CONTRACT"),
    # ---- E 合规：资金流向（支付 vs 运单启运国）----
    "SUPPORTING__FUND_FLOW": ("收款行国别", "= 启运国", "PAYMENT_INSTRUCTION", "WAYBILL"),
    # ---- 单方校验（格式/形式完整，doc2_type=None）----
    "SUPPORTING__PAYMENT_METHOD": ("支付方式", "为转账/TT/现金", "COMMERCIAL_CONTRACT", None),
    "PAYMENT__AMOUNT_IN_WORDS": ("金额大写", "完整且与小写一致", "PAYMENT_INSTRUCTION", None),
    "DRAWDOWN__PAYMENT_ACCOUNT": ("放款账号格式", "合法（12 位）", "DRAWDOWN_INSTRUCTION", None),
    "DRAWDOWN__DRAWDOWN_DATE": ("提款日/到期日", "节假日与时效校验", "DRAWDOWN_INSTRUCTION", None),
    # ====== 多方规则——不登记，前端不展示（无法用双列表达）======
    # SUPPORTING__CONTRACT_NO       合同/订单/发票/报关 多方勾稽
    # SUPPORTING__GOODS_OR_SERVICE  多单据标的物一致
    # SUPPORTING__AMOUNT            金额链 支付≤发票≤订单≤合同（四方）
    # SUPPORTING__QUANTITY          发票 vs 订单/合同（多）
    # SUPPORTING__UNIT_PRICE        发票 vs 报关/订单/合同（多）
    # SUPPORTING__DATE_AND_TERM     合同/提款/支付 日期逻辑（多）
    # SUPPORTING__VALIDITY          合同/发票盖章（多）
    # COMPLIANCE__*                 制裁/法规（专项，无确定性双列值）
}


# rule_id（新体系 R01S01~R33S0X）-> (doc1_type, doc2_type|None)
# doc2_type=None/"" 表示单文件校验；未登记表示多方/专项（归「其他交叉核对」）。
# 来源：rules_v2.py 各规则 evaluate 实际读取的文件（doc1=主文件/被校验方，doc2=比对基准）。
RULE_FILE_META: dict[str, tuple[str, str | None]] = {
    # A 授信层：提款指令 vs 授信函（双方）
    "R01S01": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R01S02": ("DRAWDOWN_INSTRUCTION", None),  # 申请书日期 vs 拟授信使用日（同一单内两字段）
    "R01S03": ("DRAWDOWN_INSTRUCTION", None),
    "R02S01": ("DRAWDOWN_INSTRUCTION", None),
    "R02S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R02S03": ("FACILITY_LETTER", None),
    "R03S01": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R04S01": ("DRAWDOWN_INSTRUCTION", None),
    "R04S02": ("DRAWDOWN_INSTRUCTION", None),
    "R04S03": ("DRAWDOWN_INSTRUCTION", None),
    "R05S01": ("DRAWDOWN_INSTRUCTION", None),
    "R05S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R06S01": ("DRAWDOWN_INSTRUCTION", None),
    "R06S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R07S01": ("DRAWDOWN_INSTRUCTION", None),
    "R07S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R07S03": ("FACILITY_LETTER", None),
    "R08S01": ("DRAWDOWN_INSTRUCTION", None),
    "R08S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R09S01": ("DRAWDOWN_INSTRUCTION", None),
    "R09S03": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R09S04": ("FACILITY_LETTER", None),
    "R10S01": ("DRAWDOWN_INSTRUCTION", None),
    "R10S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R10S03": ("FACILITY_LETTER", None),
    "R11S01": ("DRAWDOWN_INSTRUCTION", None),
    "R11S02": ("DRAWDOWN_INSTRUCTION", None),
    "R11S03": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R11S04": ("FACILITY_LETTER", None),
    "R11S05": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R11S06": ("DRAWDOWN_INSTRUCTION", None),
    "R12S01": ("DRAWDOWN_INSTRUCTION", None),
    "R12S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R12S03": ("DRAWDOWN_INSTRUCTION", None),
    "R13S01": ("DRAWDOWN_INSTRUCTION", None),
    "R13S02": ("DRAWDOWN_INSTRUCTION", None),
    "R14S01": ("DRAWDOWN_INSTRUCTION", None),
    "R14S02": ("DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"),
    "R15S01": ("DRAWDOWN_INSTRUCTION", None),
    # B 资金拆分：提款/授信函 vs 支付指令
    "R16S01": ("DRAWDOWN_INSTRUCTION", "PAYMENT_INSTRUCTION"),
    "R17S01": ("DRAWDOWN_INSTRUCTION", "PAYMENT_INSTRUCTION"),
    "R17S02": ("DRAWDOWN_INSTRUCTION", "PAYMENT_INSTRUCTION"),
    "R17S03": ("PAYMENT_INSTRUCTION", None),
    "R18S01": ("DRAWDOWN_INSTRUCTION", "PAYMENT_INSTRUCTION"),
    "R19S01": ("FACILITY_LETTER", "PAYMENT_INSTRUCTION"),
    # C/E 贸易背景 + 合规
    # 双方可比对的（两个单据）——
    "R23S01": ("WAYBILL", "CUSTOMS_DECLARATION"),           # 提单号：运单 = 报关单
    "R24S04": ("PAYMENT_INSTRUCTION", "COMMERCIAL_CONTRACT"),  # 支付附言 vs 合同/订单
    "R24S05": ("DRAWDOWN_INSTRUCTION", "COMMERCIAL_CONTRACT"),  # 用途 vs 合同标的
    "R24S08": ("FACILITY_LETTER", "COMMERCIAL_CONTRACT"),  # 标的 vs FOL 用途
    "R25S06": ("DRAWDOWN_INSTRUCTION", "PAYMENT_INSTRUCTION"),  # 支付日 vs 提款日
    "R26S01": ("COMMERCIAL_CONTRACT", "PAYMENT_INSTRUCTION"),   # 卖方 = 支付收款人
    "R26S05": ("COMMERCIAL_CONTRACT", "FACILITY_LETTER"),       # 买方 = 借款人
    "R30S01": ("PROFORMA_INVOICE", "CUSTOMS_DECLARATION"),      # 发票单价 vs 报关单价
    # 单文件校验（格式/形式完整/必填）——
    "R22S02": ("CUSTOMS_DECLARATION", None),    # 报关单合同号必填
    "R23S02": ("WAYBILL", None),                # 运单提单号必填
    "R26S02": ("CUSTOMS_DECLARATION", None),    # 报关单主体
    "R26S06": ("CUSTOMS_DECLARATION", None),    # 报关单主体
    "R27S01": ("PAYMENT_INSTRUCTION", None),    # 收款行国别必填
    "R27S02": ("PAYMENT_INSTRUCTION", None),
    "R27S03": ("PAYMENT_INSTRUCTION", None),
    "R31S04": ("COMMERCIAL_CONTRACT", None),    # 合同有效性
    "R32S01": ("PAYMENT_INSTRUCTION", None),    # 收款账号
    # 未登记（多方勾稽 / 纯合规 / 专项，归「其他交叉核对」）：
    #   R20S01 合同号(合同/订单/发票/报关)  R21S01 订单号  R22S01 报关合同号(多方)
    #   R24S01 标的跨文件  R24S02 标的包含  R24S03/R24S06/R24S07/R24S09 标的/禁止领域
    #   R25S01 日期&账期(多方)  R25S02/R25S03/R25S04 账期
    #   R28S01 金额链(支付≤发票≤订单≤合同)  R28S02 合同≥订单≥发票  R29S01 数量(多)
    #   R30S02 单价(合同=订单=发票)  R30S03 单价  R31S01/R31S02/R31S03 盖章
    #   R33S01 支付方式  （另含制裁筛查/法规等专项）
}


def get_rule_meta(rule_id: str) -> dict | None:
    """返回 {short_name, rule_text, doc1_type, doc2_type}；未登记（多方/专项）返回 None。

    优先查新体系 RULE_FILE_META（R01S01~R33S0X），再回退旧 _META。
    doc2_type 为 None 表示单方校验。
    """
    hit = RULE_FILE_META.get(rule_id)
    if hit is not None:
        d1, d2 = hit
        return {"short_name": "", "rule_text": "", "doc1_type": d1 or "", "doc2_type": d2 or ""}
    hit = _META.get(rule_id)
    if hit is None:
        return None
    short_name, rule_text, d1, d2 = hit
    return {"short_name": short_name, "rule_text": rule_text, "doc1_type": d1, "doc2_type": d2}


def type_short_cn(type_code: str | None) -> str:
    """文件类型 → 简短中文名（找不到回退原 code，空则空串）。"""
    if not type_code:
        return ""
    return TYPE_SHORT_CN.get(type_code, type_code)
