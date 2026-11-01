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
  category?: '单据类' | '流程类' | '审核类' | '金额与条款' | '其他'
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
 * 内置术语表：覆盖规则审核结论/原因/建议里高频出现的专业词。
 * 后续由慧眼助手术语 API 接管后，此表作为离线兜底。
 */
export const STATIC_GLOSSARY: GlossaryTerm[] = [
  {
    term: '授信函',
    definition: '银行向借款人出具、载明授信额度与主要条件的函件，是贷款业务的基础依据文件。',
    detail: '审核时常以授信函中的合同号、额度、用途、利率、期限作为与其他单据交叉核对的基准。',
    aliases: ['授信通知书', 'facility letter'],
    category: '单据类',
  },
  {
    term: '提款',
    definition: '借款人按授信条件实际支用贷款资金的行为，对应提款申请与放款操作。',
    aliases: ['提款申请', '支用', 'drawdown'],
    category: '流程类',
  },
  {
    term: '汇款附言',
    definition: '付款/汇款指令中附带的说明文字，用于标注款项用途、合同号或收款说明。',
    detail: '跨境付款常要求附言与贸易背景/合同一致；附言不符可能触发人工核实。',
    aliases: ['附言', '汇款用途', 'remittance remark', 'payment remark'],
    category: '单据类',
  },
  {
    term: '交叉核对',
    definition: '将两份或多份材料中的同一要素（如金额、合同号、币种）相互比对，确认是否一致。',
    aliases: ['交叉比对', '交叉检查', 'cross check'],
    category: '审核类',
  },
  {
    term: '专项检查',
    definition: '针对单份材料或特定风险点设置的独立检查规则，不依赖材料之间的比对。',
    aliases: ['单项检查', '专项核查'],
    category: '审核类',
  },
  {
    term: '待核实',
    definition: '识别或审核结果尚未经有权限人员确认的状态，需人工核对后才能定论。',
    aliases: ['待确认', '待人工核实', 'needs review'],
    category: '审核类',
  },
  {
    term: '未决项',
    definition: '尚未处置完成的审核事项（如待补件、待核实、存在不一致），会随过程报告一并体现。',
    aliases: ['未决事项', '待处理事项', 'pending item'],
    category: '审核类',
  },
  {
    term: '补件',
    definition: '因材料缺失或不完整，要求借款人补充提交所需单据的处理动作。',
    aliases: ['补充材料', '退回补件', '补交'],
    category: '流程类',
  },
  {
    term: '受益人',
    definition: '款项的最终收款方；跨境付款中需核对受益人与合同/贸易背景是否匹配。',
    aliases: ['收款人', 'beneficiary'],
    category: '金额与条款',
  },
  {
    term: '币种',
    definition: '款项所使用的货币类型（如 USD、CNY、HKD），交叉核对时须保持一致。',
    aliases: ['货币', 'currency'],
    category: '金额与条款',
  },
  {
    term: '放款日',
    definition: '贷款资金实际发放到账的日期，用于核对期限、利率起算等条款。',
    aliases: ['放款日期', '起息日'],
    category: '金额与条款',
  },
  {
    term: '到期日',
    definition: '贷款应偿还的最后日期，与期限、放款日共同约束还款安排。',
    aliases: ['到期日期', 'maturity date'],
    category: '金额与条款',
  },
  {
    term: '合同号',
    definition: '贷款/贸易合同的唯一编号，是贯穿各单据交叉核对的关键标识。',
    aliases: ['贷款合同号', '合同编号', 'contract no'],
    category: '金额与条款',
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
