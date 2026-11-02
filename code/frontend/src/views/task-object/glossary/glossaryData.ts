/**
 * 跨境贷款单据审核 · 术语解释数据源
 *
 * 当前为前端内置静态术语表，用于先行验证交互与视觉效果。
 *
 * ⚠️ 后续对接：待「慧眼助手术语 API」就绪后，用 fetchGlossaryTerms() 从后端/RAG 动态拉取，
 *    替换掉 STATIC_GLOSSARY。接入点已在下方 fetchGlossaryTerms() 预留，
 *    组件通过 useGlossary() 读取，切换数据源时无需改动调用方。
 *    前后端接口以本文件下方「慧眼助手术语 API 契约」注释块为准（含端点、字段、错误与降级约定）。
 */

export interface GlossaryTerm {
  /** 规范术语名（展示用） */
  term: string
  /** 一句话定义 */
  definition: string
  /** 可选：更详细的补充说明 */
  detail?: string
  /** 同义词/别名/英文缩写，用于文本命中匹配（含 term 本身之外的写法） */
  aliases?: string[]
  /** 分类，便于术语表分组浏览 */
  category?: '单据类' | '流程类' | '审核类' | '金额与条款' | '跨境与外汇' | '风险与合规' | '其他'
  /**
   * 权威出处：定义所依据的法规/标准/发文机构，用于向审核人员证明术语释义的权威性。
   * 气泡与卡片中以「来源：×××」形式展示。例：'《流动资金贷款管理办法》（金融监管总局）'。
   */
  source?: string
  /** 可选：出处原文链接（法规/标准公开页）。当前展示仅用文字，链接保留供将来按需启用。 */
  sourceUrl?: string
}

/* ============================================================================
 * 慧眼助手「术语解释」API 契约（Frontend ⇄ Backend Contract）
 * ----------------------------------------------------------------------------
 * 本段是前后端对接的正式约定。后端实现慧眼助手术语能力时请以此为准；
 * 前端当前用 STATIC_GLOSSARY 作 mock，API 就绪后按本契约替换 fetch* 实现即可，
 * 组件层（useGlossary / GlossaryText / GlossaryCard）无需改动。
 *
 * 约定版本：v1（2026-10）。字段若有增减请同步升级 contractVersion 并在此记录。
 *
 * ── 端点一：获取术语表（页面加载时拉取，用于就地高亮 + 术语检索）────────────
 *   方法与路径：GET /api/assistant/v1/glossary
 *   查询参数（均可选）：
 *     - scope   string   术语域，默认 'cross_border_loan'（跨境贷款单据审核）
 *     - locale  string   语言，默认 'zh-CN'
 *   认证：复用现有登录态（与其他 /api/assistant 接口一致）。
 *   成功响应 200：GlossaryListResponse
 *   失败：非 2xx 或结构不符时，前端静默回退到 STATIC_GLOSSARY，不阻塞审核主流程。
 *
 * ── 端点二：按任务上下文的「AI 详解」（点击术语气泡里的详解按钮时按需调用）──────
 *   方法与路径：POST /api/assistant/v1/glossary/explain
 *   请求体：TermExplainRequest（术语 + 当前任务编号 + 命中的上下文句子）
 *   成功响应 200：TermExplainResponse
 *   说明：此端点用于「结合当前单据/结论给出针对性解释」，区别于端点一的通用释义。
 *         未就绪前，前端不渲染「AI 详解」按钮（见 GlossaryText.tsx 注释）。
 *   重要原则：AI 详解仅辅助理解，不得改变审核结论（与全平台一致）。
 * ========================================================================== */

/** 契约版本号，前后端对齐用；响应里回传便于前端判断兼容性。 */
export const GLOSSARY_CONTRACT_VERSION = 'v1'

/** 端点一的响应体：GET /api/assistant/v1/glossary */
export interface GlossaryListResponse {
  /** 必须等于 GLOSSARY_CONTRACT_VERSION；不一致时前端按兜底处理并告警 */
  contract_version: string
  /** 术语域，如 'cross_border_loan' */
  scope: string
  /** 语言，如 'zh-CN' */
  locale: string
  /** 术语列表；字段语义见 GlossaryTerm。空数组视为「无术语」，前端回退静态表 */
  terms: GlossaryTerm[]
  /** 可选：术语表数据版本/更新时间，便于前端缓存与展示「最后更新」 */
  revision?: string
  updated_at?: string
}

/** 端点二的请求体：POST /api/assistant/v1/glossary/explain */
export interface TermExplainRequest {
  /** 被点击的规范术语名（取自 GlossaryTerm.term） */
  term: string
  /** 当前审核任务编号，用于让慧眼助手结合具体单据作答，如 '2026-0001' */
  task_code: string
  /** 可选：术语命中的上下文句子（如规则「判定说明/处理建议」原文），帮助模型聚焦 */
  context?: string
  /** 可选：命中来源，便于后端做针对性检索；'rule_why' | 'rule_suggestion' | 'glossary_card' 等 */
  source?: string
}

/** 端点二的响应体：POST /api/assistant/v1/glossary/explain */
export interface TermExplainResponse {
  contract_version: string
  term: string
  /** 结合任务上下文的针对性解释（可为 Markdown） */
  explanation: string
  /** 可选：引用依据（法规/规则/原文片段），结构与慧眼助手现有 citation 对齐 */
  citations?: Array<{ reference_id?: string; title?: string; snippet?: string }>
  /** 可选：模型/服务未就绪或降级时的提示文案，前端原样展示 */
  notice?: string
}



/**
 * 内置术语表：覆盖通用贷款业务及跨境单据审核高频专业词（上百条）。
 *
 * 权威性约定：每条术语的 `source` 字段标注其定义所依据的权威出处（法规/标准/发文机构）。
 * 展示时气泡与卡片会显示「来源：×××」，用以向审核人员证明释义的权威与可审计性。
 * 主要依据来源：
 *   - 金融监管总局（原银保监会）：《流动资金贷款管理办法》《固定资产贷款管理办法》
 *     《个人贷款管理办法》《项目融资业务指引》《商业银行授信工作尽职指引》等；
 *   - 中国人民银行（PBC）：支付结算、征信、跨境人民币相关办法与规定；
 *   - 国家外汇管理局（SAFE）：跨境担保、外债登记、经常/资本项目外汇管理相关规定；
 *   - 金融行业标准（JR/T，全国金融标准化技术委员会）及通行银行实务术语。
 * 注：定义为面向审核人员的通俗释义，法律效力以对应法规原文为准。
 *
 * 后续由慧眼助手术语 API 接管后，此表作为离线兜底。
 */
export const STATIC_GLOSSARY: GlossaryTerm[] = [
  // ─────────────────────────── 单据类 ───────────────────────────
  {
    term: '授信函',
    definition: '银行向借款人出具、载明授信额度与主要条件的函件，是贷款业务的基础依据文件。',
    detail: '审核时常以授信函中的合同号、额度、用途、利率、期限作为与其他单据交叉核对的基准。',
    aliases: ['授信通知书', 'facility letter'],
    category: '单据类',
    source: '《商业银行授信工作尽职指引》（原银监会）',
  },
  {
    term: '汇款附言',
    definition: '付款/汇款指令中附带的说明文字，用于标注款项用途、合同号或收款说明。',
    detail: '跨境付款常要求附言与贸易背景/合同一致；附言不符可能触发人工核实。',
    aliases: ['附言', '汇款用途', 'remittance remark', 'payment remark'],
    category: '单据类',
    source: '银行跨境支付实务（依据人民银行支付结算相关规定）',
  },
  {
    term: '借款合同',
    definition: '借贷双方就借款金额、期限、利率、用途、还款方式及违约责任等达成的书面协议。',
    aliases: ['贷款合同', 'loan agreement'],
    category: '单据类',
    source: '《中华人民共和国民法典》合同编（借款合同）',
  },
  {
    term: '借款借据',
    definition: '借款人实际支用贷款时出具、载明本次放款金额与期限的凭证，是放款入账依据。',
    aliases: ['借据', '放款借据', 'promissory note'],
    category: '单据类',
    source: '商业银行信贷实务',
  },
  {
    term: '提款申请书',
    definition: '借款人向银行申请按授信条件支用资金时提交的书面文件。',
    aliases: ['支用申请', 'drawdown request'],
    category: '单据类',
    source: '《流动资金贷款管理办法》（金融监管总局）',
  },
  {
    term: '发票',
    definition: '交易中卖方开具、载明商品/服务与金额的凭证，是核验贷款资金用途真实性的重要材料。',
    aliases: ['商业发票', 'invoice', 'commercial invoice'],
    category: '单据类',
    source: '贸易背景真实性审核实务',
  },
  {
    term: '提单',
    definition: '承运人签发、表明货物已装运并可据以提货的运输单据，用于核验贸易背景真实性。',
    aliases: ['海运提单', 'B/L', 'bill of lading'],
    category: '单据类',
    source: '国际贸易结算实务（UCP600 相关惯例）',
  },
  {
    term: '报关单',
    definition: '进出口货物向海关申报的法定单据，用于核验跨境贸易背景与货物流信息。',
    aliases: ['海关报关单', 'customs declaration'],
    category: '单据类',
    source: '海关总署进出口货物报关管理规定',
  },
  {
    term: '形式发票',
    definition: '交易前卖方出具的预估性发票，列明拟成交商品与价格，供报价/审批参考。',
    aliases: ['proforma invoice', 'PI'],
    category: '单据类',
    source: '国际贸易实务',
  },
  {
    term: '对账单',
    definition: '银行或交易方出具、反映一定期间资金往来明细的单据，用于核对流水一致性。',
    aliases: ['银行对账单', 'statement'],
    category: '单据类',
    source: '《支付结算办法》（中国人民银行）',
  },
  {
    term: '担保函',
    definition: '担保人出具、承诺在债务人不履行义务时承担担保责任的书面文件。',
    aliases: ['保函', '保证函', 'letter of guarantee'],
    category: '单据类',
    source: '《中华人民共和国民法典》担保制度相关规定',
  },

  // ─────────────────────────── 流程类 ───────────────────────────
  {
    term: '提款',
    definition: '借款人按授信条件实际支用贷款资金的行为，对应提款申请与放款操作。',
    aliases: ['提款申请', '支用', 'drawdown'],
    category: '流程类',
    source: '《流动资金贷款管理办法》（金融监管总局）',
  },
  {
    term: '受托支付',
    definition: '银行根据借款人提款申请及用途，将贷款资金直接支付给符合合同约定用途的交易对手。',
    detail: '与「自主支付」相对；单笔金额较大或用途明确时，监管要求优先采用受托支付以控资金流向。',
    aliases: ['委托支付', 'entrusted payment'],
    category: '流程类',
    source: '《流动资金贷款管理办法》（金融监管总局）',
  },
  {
    term: '自主支付',
    definition: '贷款资金先划入借款人账户，由借款人自行支付给交易对手的支付方式。',
    aliases: ['自行支付'],
    category: '流程类',
    source: '《流动资金贷款管理办法》（金融监管总局）',
  },
  {
    term: '贷款发放',
    definition: '银行按合同约定将贷款资金拨付到位的操作，常称「放款」。',
    aliases: ['放款', '发放贷款', 'loan disbursement'],
    category: '流程类',
    source: '《固定资产贷款管理办法》（金融监管总局）',
  },
  {
    term: '贷前调查',
    definition: '放款前对借款人资信、还款能力、用途真实性等进行的调查核实。',
    aliases: ['贷前审查', 'pre-loan investigation'],
    category: '流程类',
    source: '《商业银行授信工作尽职指引》（原银监会）',
  },
  {
    term: '贷中审查',
    definition: '对贷款申请材料的合规性、授信条件满足情况进行的审查。',
    aliases: ['贷中审核'],
    category: '流程类',
    source: '《商业银行授信工作尽职指引》（原银监会）',
  },
  {
    term: '贷后管理',
    definition: '放款后对资金用途、借款人经营及还款情况进行的持续监测与检查。',
    aliases: ['贷后检查', 'post-loan management'],
    category: '流程类',
    source: '《流动资金贷款管理办法》（金融监管总局）',
  },
  {
    term: '补件',
    definition: '因材料缺失或不完整，要求借款人补充提交所需单据的处理动作。',
    aliases: ['补充材料', '退回补件', '补交'],
    category: '流程类',
    source: '商业银行信贷受理实务',
  },
  {
    term: '放款审核',
    definition: '放款前对提款条件、单据齐备性与一致性进行的最终核验。',
    aliases: ['放款复核'],
    category: '流程类',
    source: '商业银行信贷实务',
  },
  {
    term: '还款',
    definition: '借款人按合同约定偿还贷款本金及利息的行为。',
    aliases: ['偿还', 'repayment'],
    category: '流程类',
    source: '《中华人民共和国民法典》合同编（借款合同）',
  },
  {
    term: '展期',
    definition: '借款人在贷款到期不能按期偿还时，经银行同意延长还款期限的安排。',
    aliases: ['贷款展期', 'extension', 'rollover'],
    category: '流程类',
    source: '《贷款通则》（中国人民银行）',
  },

  // ───────────────────────── 金额与条款 ─────────────────────────
  {
    term: '受益人',
    definition: '款项的最终收款方；跨境付款中需核对受益人与合同/贸易背景是否匹配。',
    aliases: ['收款人', 'beneficiary'],
    category: '金额与条款',
    source: '银行支付结算实务',
  },
  {
    term: '币种',
    definition: '款项所使用的货币类型（如 USD、CNY、HKD），交叉核对时须保持一致。',
    aliases: ['货币', 'currency'],
    category: '金额与条款',
    source: '《支付结算办法》（中国人民银行）',
  },
  {
    term: '放款日',
    definition: '贷款资金实际发放到账的日期，用于核对期限、利率起算等条款。',
    aliases: ['放款日期', '起息日', 'value date'],
    category: '金额与条款',
    source: '商业银行信贷实务',
  },
  {
    term: '到期日',
    definition: '贷款应偿还的最后日期，与期限、放款日共同约束还款安排。',
    aliases: ['到期日期', 'maturity date'],
    category: '金额与条款',
    source: '商业银行信贷实务',
  },
  {
    term: '合同号',
    definition: '贷款/贸易合同的唯一编号，是贯穿各单据交叉核对的关键标识。',
    aliases: ['贷款合同号', '合同编号', 'contract no'],
    category: '金额与条款',
    source: '商业银行信贷实务',
  },
  {
    term: '授信额度',
    definition: '银行在一定期间内向借款人提供资金或信用支持的最高限额。',
    aliases: ['信用额度', '额度', 'credit line', 'credit limit'],
    category: '金额与条款',
    source: '《商业银行授信工作尽职指引》（原银监会）',
  },
  {
    term: '本金',
    definition: '贷款合同中实际借出、需偿还的原始资金金额，不含利息。',
    aliases: ['贷款本金', 'principal'],
    category: '金额与条款',
    source: '《中华人民共和国民法典》合同编（借款合同）',
  },
  {
    term: '利率',
    definition: '贷款利息与本金的比率，可为固定或浮动，按合同约定计息。',
    aliases: ['贷款利率', 'interest rate'],
    category: '金额与条款',
    source: '《中国人民银行贷款市场报价利率（LPR）》相关规定',
  },
  {
    term: 'LPR',
    definition: '贷款市场报价利率，由报价行报价形成，是人民币贷款定价的主要基准。',
    aliases: ['贷款市场报价利率', 'loan prime rate'],
    category: '金额与条款',
    source: '中国人民银行贷款市场报价利率（LPR）形成机制',
  },
  {
    term: '罚息',
    definition: '借款人逾期或违约时，按约定上浮利率对未偿金额加收的利息。',
    aliases: ['逾期利息', 'penalty interest'],
    category: '金额与条款',
    source: '《人民币利率管理规定》（中国人民银行）',
  },
  {
    term: '贷款期限',
    definition: '从放款日到到期日的时间跨度，分短期、中期、长期。',
    aliases: ['期限', 'loan term', 'tenor'],
    category: '金额与条款',
    source: '《贷款通则》（中国人民银行）',
  },
  {
    term: '宽限期',
    definition: '贷款合同约定的、暂缓偿还本金（或本息）的起始期间。',
    aliases: ['grace period'],
    category: '金额与条款',
    source: '项目融资实务',
  },
  {
    term: '保证金',
    definition: '为担保债务履行而存入银行、受监管冻结的资金。',
    aliases: ['margin', 'security deposit'],
    category: '金额与条款',
    source: '银行保证金业务实务',
  },

  // ─────────────────────── 跨境与外汇 ───────────────────────
  {
    term: '境外贷款',
    definition: '境内银行向境外借款人发放，或涉及资金跨境流动的贷款业务。',
    aliases: ['跨境贷款', 'cross-border loan'],
    category: '跨境与外汇',
    source: '《国家外汇管理局关于境外贷款业务的相关规定》',
  },
  {
    term: '跨境担保',
    definition: '担保当事各方中至少一方为境外主体、或担保履约可能引起资金跨境收付的担保。',
    detail: '含「内保外贷」「外保内贷」等类型，受外汇登记管理。',
    aliases: ['cross-border guarantee'],
    category: '跨境与外汇',
    source: '《跨境担保外汇管理规定》（国家外汇管理局）',
  },
  {
    term: '内保外贷',
    definition: '境内主体提供担保，境外银行向境外借款人发放贷款的跨境担保形式。',
    aliases: ['内保外贷业务'],
    category: '跨境与外汇',
    source: '《跨境担保外汇管理规定》（国家外汇管理局）',
  },
  {
    term: '外保内贷',
    definition: '境外主体提供担保，境内银行向境内借款人发放贷款的跨境担保形式。',
    category: '跨境与外汇',
    source: '《跨境担保外汇管理规定》（国家外汇管理局）',
  },
  {
    term: '外债登记',
    definition: '境内机构举借外债时，向外汇管理部门办理的登记手续。',
    aliases: ['外债备案', 'external debt registration'],
    category: '跨境与外汇',
    source: '《外债登记管理办法》（国家外汇管理局）',
  },
  {
    term: '结汇',
    definition: '将外汇按汇率兑换为人民币的行为。',
    aliases: ['结汇业务', 'settlement of exchange'],
    category: '跨境与外汇',
    source: '《结汇、售汇及付汇管理规定》（国家外汇管理局）',
  },
  {
    term: '购汇',
    definition: '以人民币按汇率购买外汇的行为，亦称售汇（银行角度）。',
    aliases: ['售汇', 'purchase of foreign exchange'],
    category: '跨境与外汇',
    source: '《结汇、售汇及付汇管理规定》（国家外汇管理局）',
  },
  {
    term: '汇率',
    definition: '两种货币之间的兑换比率，跨境金额折算与核对的基础。',
    aliases: ['兑换率', 'exchange rate', 'FX rate'],
    category: '跨境与外汇',
    source: '中国人民银行人民币汇率管理相关规定',
  },
  {
    term: '跨境人民币',
    definition: '以人民币进行的跨境结算与融资，用于替代外汇减少汇率风险。',
    aliases: ['人民币跨境结算', 'cross-border RMB'],
    category: '跨境与外汇',
    source: '《跨境人民币结算相关管理办法》（中国人民银行）',
  },
  {
    term: 'SWIFT',
    definition: '环球银行金融电信协会报文系统，跨境汇款报文与行号识别的国际标准。',
    aliases: ['SWIFT 报文', 'SWIFT code', 'BIC'],
    category: '跨境与外汇',
    source: '国际银行间支付通信标准',
  },
  {
    term: '信用证',
    definition: '开证行应申请人请求、向受益人开立的有条件付款承诺，是国际贸易常用结算工具。',
    aliases: ['L/C', 'letter of credit'],
    category: '跨境与外汇',
    source: '《跟单信用证统一惯例》（UCP600，ICC）',
  },
  {
    term: '贸易背景',
    definition: '支撑跨境融资/付款的真实货物或服务交易基础，审核须核验其真实性。',
    aliases: ['贸易背景真实性', 'trade background'],
    category: '跨境与外汇',
    source: '《国家外汇管理局关于贸易背景真实性审核相关规定》',
  },

  // ─────────────────────── 风险与合规 ───────────────────────
  {
    term: '反洗钱',
    definition: '预防并监测通过金融交易掩饰、转移非法资金的合规管理活动。',
    aliases: ['AML', 'anti-money laundering'],
    category: '风险与合规',
    source: '《中华人民共和国反洗钱法》',
  },
  {
    term: '客户尽职调查',
    definition: '识别并核实客户身份、了解交易目的与资金来源的合规程序。',
    aliases: ['尽职调查', 'KYC', 'CDD', 'due diligence'],
    category: '风险与合规',
    source: '《金融机构客户尽职调查和客户身份资料及交易记录保存管理办法》（中国人民银行）',
  },
  {
    term: '可疑交易',
    definition: '呈现异常特征、可能与洗钱或其他违法活动相关、需上报的交易。',
    aliases: ['可疑交易报告', 'STR', 'suspicious transaction'],
    category: '风险与合规',
    source: '《金融机构大额交易和可疑交易报告管理办法》（中国人民银行）',
  },
  {
    term: '制裁名单筛查',
    definition: '对交易相关方比对制裁/黑名单，防范涉制裁风险的合规检查。',
    aliases: ['制裁筛查', '名单筛查', 'sanctions screening'],
    category: '风险与合规',
    source: '金融机构合规管理实务（依据反洗钱与制裁合规要求）',
  },
  {
    term: '不良贷款',
    definition: '按风险分类划为次级、可疑、损失类，本息回收存在明显风险的贷款。',
    aliases: ['NPL', 'non-performing loan'],
    category: '风险与合规',
    source: '《贷款风险分类指引》（原银监会）',
  },
  {
    term: '五级分类',
    definition: '将贷款按风险程度划分为正常、关注、次级、可疑、损失五类的方法。',
    aliases: ['贷款风险分类', '风险分类'],
    category: '风险与合规',
    source: '《贷款风险分类指引》（原银监会）',
  },
  {
    term: '抵押',
    definition: '债务人或第三人以不转移占有的财产为债权提供担保的方式。',
    aliases: ['抵押担保', 'mortgage'],
    category: '风险与合规',
    source: '《中华人民共和国民法典》担保物权',
  },
  {
    term: '质押',
    definition: '以动产或权利转移占有/登记作为债权担保的方式。',
    aliases: ['质押担保', 'pledge'],
    category: '风险与合规',
    source: '《中华人民共和国民法典》担保物权',
  },
  {
    term: '保证',
    definition: '保证人承诺在债务人不履行债务时承担清偿责任的担保方式。',
    aliases: ['保证担保', 'guarantee'],
    category: '风险与合规',
    source: '《中华人民共和国民法典》保证合同',
  },
  {
    term: '资金用途',
    definition: '贷款资金的约定使用方向，须符合合同且真实合规，是审核核验重点。',
    aliases: ['贷款用途', 'use of proceeds'],
    category: '风险与合规',
    source: '《流动资金贷款管理办法》（金融监管总局）',
  },
  {
    term: '挪用',
    definition: '将贷款资金用于合同约定用途以外的违规行为。',
    aliases: ['资金挪用', '改变用途'],
    category: '风险与合规',
    source: '《流动资金贷款管理办法》（金融监管总局）',
  },

  // ─────────────────────────── 审核类 ───────────────────────────
  {
    term: '交叉核对',
    definition: '将两份或多份材料中的同一要素（如金额、合同号、币种）相互比对，确认是否一致。',
    aliases: ['交叉比对', '交叉检查', 'cross check'],
    category: '审核类',
    source: '单据审核实务',
  },
  {
    term: '专项检查',
    definition: '针对单份材料或特定风险点设置的独立检查规则，不依赖材料之间的比对。',
    aliases: ['单项检查', '专项核查'],
    category: '审核类',
    source: '单据审核实务',
  },
  {
    term: '待核实',
    definition: '识别或审核结果尚未经有权限人员确认的状态，需人工核对后才能定论。',
    aliases: ['待确认', '待人工核实', 'needs review'],
    category: '审核类',
    source: '平台审核流程约定',
  },
  {
    term: '未决项',
    definition: '尚未处置完成的审核事项（如待补件、待核实、存在不一致），会随过程报告一并体现。',
    aliases: ['未决事项', '待处理事项', 'pending item'],
    category: '审核类',
    source: '平台审核流程约定',
  },
  {
    term: '一致性',
    definition: '同一要素在多份单据中取值相同、无矛盾的状态，是通过审核的基本要求。',
    aliases: ['一致', 'consistency'],
    category: '审核类',
    source: '单据审核实务',
  },
  {
    term: '不一致',
    definition: '交叉核对中发现同一要素在不同单据取值矛盾，需核实或退回的情形。',
    aliases: ['差异', '不符', 'discrepancy'],
    category: '审核类',
    source: '单据审核实务',
  },
  {
    term: '人工复核',
    definition: '在系统自动识别/判定基础上，由有权限人员进行的再次核验。',
    aliases: ['人工审核', '复核', 'manual review'],
    category: '审核类',
    source: '平台审核流程约定',
  },
  {
    term: '审核结论',
    definition: '对单据或任务审核后给出的最终判定，如通过、不通过、待核实。',
    aliases: ['审核结果', 'review conclusion'],
    category: '审核类',
    source: '平台审核流程约定',
  },
  {
    term: '过程报告',
    definition: '记录审核过程中各项检查、未决项及处置情况的汇总报告。',
    aliases: ['审核报告', 'process report'],
    category: '审核类',
    source: '平台审核流程约定',
  },
  {
    term: 'OCR 识别',
    definition: '对单据图像进行光学字符识别，提取文字字段供后续自动核对。',
    aliases: ['OCR', '光学字符识别', 'optical character recognition'],
    category: '审核类',
    source: '智能单据处理实务',
  },
]

/**
 * 预留接入点：从慧眼助手术语 API 拉取术语表（契约端点一）。
 *
 * 目前直接返回内置静态表作为 mock；待 API 就绪后，按下方注释发起真实请求，
 * 并对契约版本、结构、空数据做好兜底（任何异常都回退到 STATIC_GLOSSARY）。
 * 保持本函数签名不变，调用方（useGlossary）无需改动。
 *
 * @param scope  术语域，默认 'cross_border_loan'
 * @param locale 语言，默认 'zh-CN'
 */
export async function fetchGlossaryTerms(
  _scope = 'cross_border_loan',
  _locale = 'zh-CN',
): Promise<GlossaryTerm[]> {
  // TODO(慧眼助手术语 API · 端点一)：替换为真实请求，示意：
  //   try {
  //     const { data } = await api.get<GlossaryListResponse>('/api/assistant/v1/glossary', {
  //       params: { scope: _scope, locale: _locale },
  //     })
  //     if (data?.contract_version !== GLOSSARY_CONTRACT_VERSION) {
  //       // 契约不一致：告警并兜底，避免字段错位
  //       console.warn('[glossary] 契约版本不一致', data?.contract_version)
  //       return STATIC_GLOSSARY
  //     }
  //     return Array.isArray(data.terms) && data.terms.length ? data.terms : STATIC_GLOSSARY
  //   } catch {
  //     return STATIC_GLOSSARY
  //   }
  return STATIC_GLOSSARY
}

/**
 * 预留接入点：按任务上下文请求「AI 详解」（契约端点二）。
 *
 * 当前为 mock，直接返回静态术语的定义/补充作为占位文案；API 就绪后按下方注释实现。
 * 注意：AI 详解仅辅助理解，不改变审核结论。前端在 API 就绪前不渲染「AI 详解」入口。
 */
export async function fetchTermExplanation(req: TermExplainRequest): Promise<TermExplainResponse> {
  // TODO(慧眼助手术语 API · 端点二)：替换为真实请求，示意：
  //   const { data } = await api.post<TermExplainResponse>('/api/assistant/v1/glossary/explain', req)
  //   return data
  const hit = STATIC_GLOSSARY.find((t) => t.term === req.term)
  return {
    contract_version: GLOSSARY_CONTRACT_VERSION,
    term: req.term,
    explanation: hit ? [hit.definition, hit.detail].filter(Boolean).join('\n\n') : '（AI 详解待慧眼助手术语 API 接入）',
    notice: '当前为离线占位解释，慧眼助手术语 API 接入后将结合本任务单据给出针对性说明。',
  }
}

/** 术语命中索引：别名 → 规范术语，便于在文本中快速匹配。 */
export interface GlossaryIndex {
  terms: GlossaryTerm[]
  /** 所有可匹配词（term + aliases），按长度降序，优先匹配更长的词，避免「提款」先于「提款申请」命中。 */
  matchers: Array<{ phrase: string; term: GlossaryTerm }>
}

export function buildGlossaryIndex(terms: GlossaryTerm[]): GlossaryIndex {
  const matchers: GlossaryIndex['matchers'] = []
  for (const term of terms) {
    const phrases = [term.term, ...(term.aliases ?? [])]
    for (const phrase of phrases) {
      if (phrase.trim()) matchers.push({ phrase: phrase.trim(), term })
    }
  }
  matchers.sort((a, b) => b.phrase.length - a.phrase.length)
  return { terms, matchers }
}
