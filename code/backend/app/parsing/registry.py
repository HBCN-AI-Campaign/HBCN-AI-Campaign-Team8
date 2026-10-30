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
    return next((code for names, code in HINTS if any(n in filename.lower() for n in names)), None)


def spec(key, label, data_type="text", aliases=(), required=False, visual=False, note="", choices=None):
    result=dict(key=key, label=label, data_type=data_type, aliases=list(aliases),
                required=required, visual=visual, note=note)
    if choices is not None:result['choices']=choices
    return result


B = spec("borrower", "借款人", aliases=("借款人", "Borrower"), required=True,
         note="FOL正文法律主体，不能把封面Customer Name、担保人、集团其他成员直接当作借款人；多个适用借款人未明确时置空。"
              "Borrower 段常有多家主体，按序号写成\"(1) 英文名（原文简称） / 中文法定名称\"，从第一家一直写到\n"
              "最后一家（例：\"(1) ABCD-CHINA HOLDING CORP.（ABCD China） / ABCD（中国）投资有限公司\"）；"
              "不能把 OCR 折行原样搬过来（同一行会被切成两三块、括号会被折到下一行）。")
# 这张纸是客户写给银行的：文首「致：XXXX（"贷款人"）」写的是**贷款人**（放款银行），
# 方向与"借款人"相反，绝不能取；正文只用"我司"指代客户自己。借款人凭文末签章页的
# 盖章主体认定，看不清楚就置为待核实，不猜、不跨文件补齐（肖瑶 2026-10-30）。
DDB = dict(B, required=False,
           note="借款人是客户（我司）一方，凭签章页的盖章主体名称认定；"
                "文首「致：XXXX（\"贷款人\"）」括号前是贷款人（放款银行），不得当作借款人；"
                "正文里的\"我司\"只是代词，不是名称；签章处读不到主体名称时置为待核实，不得臆测或从其他文件补齐。")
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
    "FACILITY_LETTER": [B, spec("lender_branch", "贷款人分行", aliases=("贷款人", "Lender")),
        spec("facility", "授信品种", required=True), spec("facility_amount", "授信额度", "money", required=True),
        spec("allowed_currencies", "允许币种", "list", required=True), spec("utilization_currency", "可提用币种"),
        spec("term", "授信期限"), spec("purpose", "资金用途范围"), spec("date", "授信函日期", "date"),
        spec("tranches", "授信段明细", "rows", visual=True,
             note="按授信段保留额度/币种/用途/期限/利率/受托支付门槛及block_ids；有多个适用段时汇总标量置空，不跨段拼接。"
                  "Facility/Amount 正文里\"(1)~(4)\"是四个授信段，要逐条列全、各带额度；下一级\"(a)(b)\"是(2)的子品种，"
                  "用2(a)/2(b)接着列，不要并行成新的(5)(6)；不要落 OCR 折行。")],
    "DRAWDOWN_INSTRUCTION": [DDB, spec("date", "申请日期", "date", ("日期", "Date")),
        spec("lender_branch", "贷款人分行"), spec("facility_letter_date", "授信函日期", "date"), C, A,
        spec("tranche", "拟使用授信段"), spec("facility", "拟使用授信", required=True),
        spec("drawdown_date", "拟提款日", "date", ("拟授信使用日", "拟提款日", "Proposed Utilization Date"), True),
        spec("maturity_date", "到期日", "date", ("到期日", "Maturity Date"), True),
        spec("interest_period", "利息期", visual=True,
             choices={"1个月":["1 month"],"2个月":["2 months"],"3个月":["3 months"],"6个月":["6 months"]}), spec("interest_rate", "贷款利率", visual=True,
             note="(g)项先写\"按以下第（X）项计算\"，须从(g)连续读到(h)，逐条核对(i)(ii)(iii)(iv)各自编号后到底是什么，"
                  "(iii)(iv)常常跨到下一页，不能只看当前页。选中LPR时后面印的是 [1]/[5] 两个方框，业务员用手写勾号（√）点在被选的那个框上，"
                  "勾的上升笔画常把方框的右括号盖掉，OCR 就会读成裸数字：\"1[5]年\"是勾了 1，\"[1]5年\"是勾了 5，"
                  "不要把这种被勾号压掉的方框当成删除线；只有横线或叉号真正穿过数字的才是未选。"
                  "两个选项都带框、也看不出勾号时视为没定下来，不得落表。"
                  "落表格式：\"[1]年期LPR 减年利率3%\"；固定利率则落\"固定利率X%\"。"),
        spec("purpose", "提款用途", required=True, visual=True,
             aliases=("用途(请在授信函约定的用途范围内填写)",),
             note="核对用途各层级的实际所选项与补充文字，不把全部印刷选项拼成所选用途；未选/划删不可作为有效值。"),
        spec("payment_account", "放款账号", "account", ("放款账号", "放款指示", "Payment Instructions"), True),
        spec("disbursement_method", "放款方式", required=True, visual=True,
             choices={"银行受托支付":["Bank entrusted payment"],"借款人自主支付":["Borrower autonomous payment"]},
             note="勾选、叉号、划线删除必须结合填表说明及同组选项判断；叉号不恒等于否，横线不恒等于未选，不确定置空。"),
        spec("commitment", "承诺内容", aliases=("我司兹此确认", "We confirm that"), visual=True,
             note="出处：字段识别（授信部分）中英文授信使用申请书第16行、A16既定承诺内容字段。"
                  "读取第2章（2. 我司兹此确认 / We confirm that）及其跨页续文，保留原文子项、适用条件、删改与证据block_ids。"
                  "不得以预设标准承诺或其他文件代替当前原文；本批仅有部分页面时保留原文片段及范围/缺口，不宣称完整。")],
    "PAYMENT_INSTRUCTION": [C, A, spec("amount_in_words", "金额大写"),
        spec("payee", "收款人", required=True), spec("payee_account", "收款账号", "account", required=True),
        spec("payment_account", "汇款人账号", "account",
             note="按字段识别（授信部分）业务映射，核对表单右侧付款账号；不得取收款人账号或同名其他账号。"), spec("remitter_name", "汇款人", required=True),
        PAYCOUNTRY, spec("payment_date", "付款日期", "date"), spec("purpose", "汇款附言"),
        # 诸葛字段总览列出、我方先前未抽取的支付指令字段；只做识别落表，是否用以规则为准。
        spec("payee_bank_code", "收款银行代号", aliases=("银行代号", "Bank Code Type", "Bank Code")),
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
    "PROFORMA_INVOICE": [spec("invoice_no", "发票号"), CN, ON, GOODS, D, SELLER, BUYER, A, C,
        QTY, QUNIT, UNIT, PUNIT, ITEMS, PAYCOUNTRY, spec("payment_terms", "付款条款", aliases=("Payment", "Payment Terms", "Terms of Payment"))],
}
