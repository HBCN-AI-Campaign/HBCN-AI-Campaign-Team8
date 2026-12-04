"""Versioned business vocabulary. Keys preserve the existing rule-engine contract."""
SCHEMA_VERSION = "loan-fields/1.3"
TYPE_LABELS = {
    "FACILITY_LETTER": "授信函 / 贷款合同 (FOL)",
    "DRAWDOWN_INSTRUCTION": "授信使用申请书（提款指令）",
    "PAYMENT_INSTRUCTION": "支付指令（境外汇款申请书）",
    "COMMERCIAL_CONTRACT": "商业合同", "COMMERCIAL_ORDER": "商业订单",
    "WAYBILL": "运单 / 提单", "CUSTOMS_DECLARATION": "报关单",
    "PROFORMA_INVOICE": "形式发票",
}
HINTS = [
    (("贷款合同", "授信函", "facility", "fol"), "FACILITY_LETTER"),
    (("授信请求", "提款", "使用申请", "drawdown", "utilization"), "DRAWDOWN_INSTRUCTION"),
    (("支付", "汇款", "payment", "remittance"), "PAYMENT_INSTRUCTION"),
    (("商务合同", "商业合同", "contract"), "COMMERCIAL_CONTRACT"),
    (("订单", "order"), "COMMERCIAL_ORDER"),
    (("运单", "提单", "waybill", "lading"), "WAYBILL"),
    (("报关", "customs"), "CUSTOMS_DECLARATION"),
    (("发票", "invoice", "proforma"), "PROFORMA_INVOICE"),
]


def guess_type(filename: str) -> str | None:
    from .review_registry import guess_configured_type
    configured = guess_configured_type(filename)
    if configured:
        return configured
    return next((code for names, code in HINTS if any(n in filename.lower() for n in names)), None)


def spec(key, label, data_type="text", aliases=(), required=False, visual=False, note="", choices=None, visual_context=None):
    result=dict(key=key, label=label, data_type=data_type, aliases=list(aliases),
                required=required, visual=visual, note=note)
    if choices is not None:result['choices']=choices
    if visual_context is not None:result['visual_context']=visual_context
    return result


B = spec("borrower", "借款人", aliases=("借款人", "Borrower"), required=True,
         note="FOL正文法律主体，不能把封面Customer Name、担保人、集团其他成员直接当作借款人；多个适用借款人未明确时置空。"
              "Borrower段有多家主体时，按原件顺序保留每家中英文法定名称、简称及原编号，从首家读到末家。"
              "合并实际折行，不补造名称或重编号；原编号在raw_value及证据中保留，不以整理后的显示序号替代。")
DDB = dict(B, required=False,
           note="结合本件正文角色、填写主体和签章识别借款人；不要因邻近盖章关键词就认定主体。"
                "区分收件银行/贷款人、借款人和其他签署方；我司等代词不是法定名称。"
                "可参考真实签章图像及上下文，不局限中文公司后缀；保留名称原文与具体疑点，不跨文件补造名称。")
C = spec("currency", "币种", "currency_code", ("币种", "Currency", "汇款币种"), True)
A = spec("amount", "金额", "money", ("金额", "Amount", "总金额", "总价", "数额", "金额数额"), True,
         note="本单据总金额；不得选单价、授信额度、税额或其他文件金额。保留精确十进制。")
D = spec("date", "单据日期", "date", ("日期", "Date", "签约日期", "申报日期"))
CN = spec("contract_no", "合同号", aliases=("合同号", "合同编号", "合同协议号", "Contract No", "Contract Number"))
ON = spec("order_no", "订单号", aliases=("订单号", "Order No", "Purchase Order"))
GOODS = spec("goods_or_service", "标的货物/服务", aliases=("货物", "品名", "Description of Goods"))
SELLER = spec("seller", "卖方/发货人", aliases=("卖方", "销售方", "服务提供方", "Seller", "Shipper"))
BUYER = spec("buyer", "买方/收货人", aliases=("买方", "收货方", "服务接收方", "Buyer", "Consignee"))
QTY = spec("quantity", "数量", "decimal", ("数量", "Quantity"), note="货品多行时不得只取第一行；返回line_items并把汇总依据明确，单位不同不可相加。")
UNIT = spec("unit_price", "单价", "decimal", ("单价", "Unit Price"), note="明确计价单位、含税口径。只有一行实际商品时提取该行单价；G-TOTAL/TOTAL合计不是商品行，不能因存在合计就拒绝单行单价。多商品不同单价时置空并保留line_items，不取平均。")
QTY['measurement']='quantity'
UNIT['measurement']='unit_price'
QUNIT=spec('quantity_unit','数量单位','unit',note='与quantity对应的原始单位；MT/公吨/吨→MT，千克/kg→kg，卷→COILS。不得根据金额或其他文件反推。')
PUNIT=spec('price_unit','计价单位','unit',note='本字段定义为商品行Unit Price对应的数量分母单位。原件明确写元/吨等时直接取；同一商品行数量列有单位且与单价列关联清晰时，可按本表行列关系取数量单位，证据须同时包含数量单位及单价列表头/对应行。这不是通过金额计算反推。raw_value只取原件真实单位词，例如MT/千克，不拼接原件不存在的CNY/MT。单位或行列关系不明则置空，不借其他文件单位。')
WAYQTY=dict(QTY,note='用于货物比对的净数量，重量货物取Net Weight净重，不取Gross Weight毛重或卷/件数；件数单独放package_count。多个不同单位不汇总。')
ITEMS = spec("line_items", "货物明细", "rows", visual=True,
             note="逐行保留description/quantity/unit/unit_price/amount/currency/tax_basis；不能把页脚合计并入商品行。每行附block_ids。")
COUNTRY = spec("country_of_departure", "启运国", aliases=("启运国", "Country of Departure"))
PAYCOUNTRY = spec("payee_bank_country", "收款行国家", aliases=("收款行国家", "Beneficiary Bank Country", "Country/Territory"),
                  note="贷款去向取收款银行区域的Country/Territory，不取汇款人同名地址；国家不能填入收款人或销售方公司名。")
FIELDS = {
    "FACILITY_LETTER": [B, spec("lender_branch", "贷款人分行", aliases=("贷款人", "Lender"),
        note="保留原件贷款人的完整法定主体及其行事分支范围、条件和例外，不将带限定的贷款人定义缩为裸银行名。"
             "区分正文贷款人定义与签署落款简称，不因落款只写主体而删去正文已有范围；没有具体经办分行不等于贷款人主体缺失。"
             "仅按本件实际表述保留特定分行或泛指分支范围，不补造未写明的范围、不从其他文件借入分行、不把借款人或关联银行当贷款人。"
             "行事范围不等于已确认本笔具体经办分行获得授权；原件未载或多处实质冲突时保留实际可读内容和具体疑点，不猜定分行。"),
        spec("facility", "授信品种", required=True,
             note="区分原文总称与具体授信品种；保留真实适用范围及多个品种关系，不为缩短展示将具体品种改成笼统总称。"), spec("facility_amount", "授信额度", "money", required=True),
        spec("allowed_currencies", "允许币种", "list", required=True,
             note="识别对应授信品种实际允许提用的币种，结合Utilization等使用条款，不把Facility/Amount额度计价币种或折算上限当作唯一允许币种。"
                  "各品种、子段的适用范围分别保留在证据及reason/reminder，并与utilization_currency、tranches的原件来源核对；不将其他品种的许可跨范围套用。"
                  "本次适用品种或币种条款不明确时说明具体缺口，不依据额度币种猜测许可范围。"),
        spec("utilization_currency", "可提用币种",
             note="按原件逐授信品种、子段保留可提用币种及适用条件，引用真实使用条款及标题上下文；区分可提用币种与授信额度的计价/折算币种。"
                  "不同品种分别说明，不把某一品种的币种范围当作整函通用许可，也不从额度币种反推未写明的提用许可。"),
        spec("term", "授信期限"), spec("purpose", "资金用途范围"), spec("date", "授信函日期", "date"),
        spec("tranches", "授信段明细", "rows", visual=True,
             note="按授信段保留额度/币种/用途/期限/利率/受托支付门槛及block_ids；有多个适用段时汇总标量置空，不跨段拼接。"
                  "结合真实标题、编号与跨页上下文识别各主段及子段，不固定段数或假定字母项属于某个固定序号。"
                  "保留原件编号和层级，不将总额度、各品种额度、共享组额度或借款人分配额度互相替代。")],
    "DRAWDOWN_INSTRUCTION": [DDB, spec("date", "申请日期", "date", ("日期", "Date")),
        spec("lender_branch", "贷款人分行"), spec("facility_letter_date", "授信函日期", "date"), C, A,
        spec("tranche", "拟使用授信段"), spec("facility", "拟使用授信", required=True,
             note="保留原件拟使用授信的完整名称及其币种、额度上限和适用范围限定，不只留下品种标题。"
                  "授信额度上限不等于本次提款金额，不将该限定写入amount；不从其他文件补造限定或授信对应，字段提取不替代适用性审核。"),
        spec("drawdown_date", "拟提款日", "date", ("拟授信使用日", "拟提款日", "Proposed Utilization Date"), True),
        spec("maturity_date", "到期日", "date", ("到期日", "Maturity Date"), True),
        spec("interest_period", "利息期", visual=True,
             choices={"1个月":["1 month"],"2个月":["2 months"],"3个月":["3 months"],"6个月":["6 months"]}), spec("interest_rate", "贷款利率", visual=True,
             visual_context='selection_group',
             note="结合整组选项版面和填写说明，按原图判断单选、多选或组合选择，并区分印刷斜线/括号与手写标记；印刷备选仍可保留，不要求另将未选项划销。"
                   "结合同页已有标记习惯判断符号功能，不能仅因笔迹穿过印刷字符就判为划销。"
                   "把实际选择的基准、期限和加减点关联成原件支持的利率公式；不因同源 OCR/视觉报告差异或缺少 BBox、块 ID、报价而否定图像可读的工作值。"
                   "原件确有歧义时保留最佳有依据的工作读法并说明具体歧义；字段识别不负责获取基准报价或决定最终执行利率。"
                   "reason、visual_state与verification_status须一致；描述几何笔迹的穿过、交叉不等于语义上的划销，判断为选择时须说明为何该标记表示选中，不把划销和选中混作同一结论。"
                   "选中与划销等相反读法尚未消除时，保留有依据的工作候选及reason/reminder中的具体疑点，不声称已核实。"
                   "视觉raw_value逐字保留支持所选基准、期限及加减点的实际原文，分段可换行，不自加省略号；原始OCR另行保留，已凭图像核清的OCR错字不再照抄为视觉原文，reason说明实际修正。"),
        spec("purpose", "提款用途", required=True, visual=True,
             aliases=("用途(请在授信函约定的用途范围内填写)",),
             note="核对用途各层级的实际所选项与补充文字，不把全部印刷选项拼成所选用途；未选/划删不可作为有效值。"),
        spec("payment_account", "放款账号", "account", ("放款账号", "放款指示", "Payment Instructions"), True),
        spec("disbursement_method", "放款方式", required=True, visual=True,
             choices={"银行受托支付":["Bank entrusted payment"],"借款人自主支付":["Borrower autonomous payment"]},
             note="勾选、叉号、划线删除必须结合填表说明及同组选项判断；叉号不恒等于否，横线不恒等于未选，不确定置空。"),
        spec("commitment", "承诺内容", aliases=("我司兹此确认", "We confirm that"), visual=True, visual_context='continuation',
             note="出处：字段识别（授信部分）中英文授信使用申请书第16行、A16既定承诺内容字段。"
                  "读取第2章（2. 我司兹此确认 / We confirm that）及其跨页续文，保留原文子项、适用条件、删改与证据block_ids。"
                  "不得以预设标准承诺或其他文件代替当前原文；本批仅有部分页面时保留原文片段及范围/缺口，不宣称完整。"
                  "原件未使用省略号时，不以省略号替代可见子项或续文；逐字转录与工作值解释分开。")],
    "PAYMENT_INSTRUCTION": [C, A, spec("amount_in_words", "金额大写", visual=True, visual_context='deleted_text',
        note="区分当前有效文字、划销文字和邻栏账号；逐行核对笔画、删除线及续行，划销文字仅在reason中说明，不并入有效工作值。"
             "先区分连续印刷表格边界与新增划销笔画，横线穿过文字本身不足以证明删除；标记性质不清保留疑点。"
             "保留原文大写及疑似OCR错词；结合图像核清后可返回修正工作值并解释改字。与小写数值相同不是独立核实，不能因此隐藏候选冲突或反造大写；无法看清的有效部分保留疑点，不猜补。"),
        spec("payee", "收款人", required=True), spec("payee_account", "收款账号", "account", required=True),
        spec("payment_account", "汇款人账号", "account",
             aliases=("账号", "账户", "付款账号", "支付账号", "Account No./Credit Card No.",
                      "账号 Account No./Credit Card No.", "账户 Account No./Credit Card No."),
             note="按字段识别（授信部分）业务映射，以本件印刷账号标签定位，核对右邻值格及同一行的表格边界。"
                  "金额大写的手写续行可能与账号或币种OCR串栏；结合原图、原文及本件候选中的归属线索辨别，不因标签后OCR为空就认定账号未填写。"
                  "只取本件该账号栏有依据的值，不取收款人账号或同名其他账号，不以其他单据或审核结论补值，不将金额本身的数字或币种误作账号；真实无值或归属不明仍保留空值及具体疑点。"
                  "结合本件图像读法、账号标签及对应值格的位置关系自主判断归属；OCR将该值串入邻栏、或未单独输出该栏文本，本身不是相反读数，也不是必须人工确认的理由。"
                  "若仍有归属或数字疑点，指出具体位置、字形或候选冲突；模型工作判断不等于人工或原件独立核实。"), spec("remitter_name", "汇款人", required=True),
        PAYCOUNTRY, spec("payment_date", "付款日期", "date",
            note="分别识别付款日期、扣款日期和申请日期，缺值不代表等同。仅有明确字段业务映射和本件适用依据时可用派生工作值，说明来源与推导，不冒充原件直接填写值；无依据保留null。"), spec("purpose", "汇款附言"),
        # 诸葛字段总览列出、我方先前未抽取的支付指令字段；只做识别落表，是否用以规则为准。
        spec("payee_bank_code", "收款银行代号", aliases=("银行代号", "Bank Code Type", "Bank Code"),
             note="按原件逐字读取银行代号/SWIFT；相似字母或数字以实际笔画为依据，不根据银行名称或常用代号反推、补齐或替换。"
                  "模糊读数保留原文候选与疑点，不冒充外部核验。"
                  "按候选及其证据的method/text_origin说明来源：OCR及其语义整理不是PDF原生文字，图像转录是模型基于原图的读法，不因整页文字容器或汇总标签就改变来源身份。"
                  "缺少BBox/块ID只说明定位不完整，不自动否定已有原图读法或要求重识别；同源读数不构成独立验证，也不等于视觉不可用，具体未决须来自字形或候选差异。"
                  "原件转录与外部代码规范分开：符合BIC/SWIFT格式、匹配银行名称或熟悉代码不证明原件如此书写，不能据此改字或称原字已核实。"
                  "结合文字和视觉候选及各自来源核对具体差异，同源识别不算独立验证；字形仍实质未决时保留最佳有依据的工作候选，reason/reminder说明具体位置、候选差异及未决依据，标needs_review。"
                  "若已消除差异，说明直接支持所选读法的原件证据；不只沿用某次候选自报的verified或以熟悉格式作为消歧证据。"),
        spec("payee_bank_name", "收款银行名称", aliases=("银行名称", "Bank Name")),
        spec("application_date", "申请日期", "date", ("申请日期", "Application Date")),
        spec("debit_date", "扣款日期", "date", ("扣款日期", "Debit Date")),
        spec("transaction_remark", "交易附言", aliases=("交易附言", "BOP Transac."))],
    "COMMERCIAL_CONTRACT": [CN, GOODS, D, SELLER, BUYER, A, C, QTY, QUNIT, UNIT, PUNIT, ITEMS,
        spec("payment_terms", "付款条款", aliases=("Payment", "Payment Terms", "Terms of Payment")), spec("payee_account", "收款账号", "account"), PAYCOUNTRY],
    "COMMERCIAL_ORDER": [ON, CN, GOODS, D, SELLER, BUYER, A, C, QTY, QUNIT, UNIT, PUNIT, ITEMS],
    "WAYBILL": [CN, ON, spec("bill_of_lading_no", "提单号"), GOODS,
        spec("shipment_date", "装运日", "date"), SELLER, BUYER, COUNTRY, WAYQTY, QUNIT,
        dict(QTY,key='net_weight',label='净重',aliases=['Net Weight','TOTAL NET WEIGHT'],note='仅Net Weight净重，单位放weight_unit。'),
        dict(QTY,key='gross_weight',label='毛重',aliases=['Gross Weight','TOTAL GROSS WEIGHT'],note='仅Gross Weight毛重，单位放weight_unit。'),
        spec('weight_unit','重量单位','unit'),
        dict(QTY,key='package_count',label='包装件数',aliases=['TOTAL NO OF COILS','No of Packages','Package Count'],note='只取卷/件/包装数量，不取净重毛重。'),
        spec('package_unit','包装单位','unit'), spec("destination", "目的地",
             aliases=("目的地", "Port of Discharge", "Destination")), ITEMS],
    "CUSTOMS_DECLARATION": [CN, spec("bill_of_lading_no", "提单号"),
        spec("proforma_invoice_no", "形式发票号"), GOODS, D, A, C, QTY, QUNIT, UNIT, PUNIT, COUNTRY,
        spec("destination", "目的地", aliases=("目的地", "Port of Discharge", "Destination")), ITEMS],
    "PROFORMA_INVOICE": [spec("invoice_no", "发票号"),
        dict(CN, note="按本件编号/日期标签、栏格及实际文字或视觉候选区分完整合同号与独立合同日期；同一OCR块或编号与日期合并表头不表示两者都是编号。"
             "保留编号自身的日期式片段、空格和符号，不按日期格式机械截短；本件已有依据明确区分相邻独立日期时，不因文字候选将二者串读而再次索人工确认边界。"
             "说明采用读法与排除相邻日期的本件依据；真实边界仍不清时保留有依据候选和具体未决，不从合同或其他文件抄号、补符号或替本件消疑。"),
        ON, GOODS, D, SELLER, BUYER, A, C,
        QTY, QUNIT, UNIT, PUNIT,
        dict(ITEMS, note=ITEMS['note']+
             "description保留同一商品行的实际品名、型号、规格和尺寸及原文单位；分列信息可带原标签组合，不因没有独立尺寸字段而省略。"
             "保留原尺寸顺序和表达，不计算尺寸或将其乘入数量；多商品各归本行，不混入其他行、包装或合计，不从其他文件补造。"
             "原件未载规格尺寸时不添加，读取不清或归属冲突保留具体疑点。"),
        dict(PAYCOUNTRY, label="贷款去向（收货国家）",
             note="本文件按固定业务字段表读取Port of discharge对应的收货国家；保留本件原文角色和来源。"
                  "兼容字段名payee_bank_country不表示此值是收款银行国家，不能用银行Country/Territory或销售方注册国替代。"
                  "仅按本件原文取值；原文未载或含义不清时保留具体缺口，不从其他单据补造。"
                  "另有明确银行国家时保留其原文证据和角色，不覆盖本字段的收货国家。"),
        spec("payment_terms", "付款条款", aliases=("Payment", "Payment Terms", "Terms of Payment"),
             note="识别本件实际付款或结算的方式、工具、账期、起算及条件，保留O/A、T/T等表述的完整适用上下文。"
                  "区分独立贸易术语与付款条款，不因本件只有贸易术语就将其当作付款条件；同句包含真实付款约定时保留其付款内容和必要上下文。"
                  "只按本件原文取值，不从合同或其他文件补入；本件未载付款约定则保留空值并说明，不据此新增每张发票必须载有付款条款的要求，也不推断其他审核项通过。")],
}


# Context-local overrides retain the original definitions for existing loans.
from .review_registry import ScopedMapping
FIELDS = ScopedMapping(FIELDS, 'fields')
TYPE_LABELS = ScopedMapping(TYPE_LABELS, 'labels')
