import { appPath } from '@/deployment'

export function fmt(n: string | number | null | undefined): string {
  if (typeof n === 'number') {
    return Number.isFinite(n)
      ? n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
      : '待核实'
  }
  // Server decimal strings must not pass through binary floating point.
  const decimal = n?.trim().match(/^([+-]?)(\d+)(?:\.(\d+))?$/)
  if (!decimal) return '待核实'
  const [, sign, digits, fraction = ''] = decimal
  const integer = digits.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${sign === '-' ? '-' : ''}${integer}.${fraction.padEnd(2, '0')}`
}

/** 随机 ID：非安全上下文（HTTP 部署）没有 crypto.randomUUID，用 getRandomValues 兜底。
 *  助手消息、协作去重、知识库历史等页面内 ID 统一走这里，别直接调 randomUUID。 */
export function randomId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
}

/** 调试模式开关：业务页面默认不展示引擎原始 JSON（解析诊断详情等）。
 *  排障时在 URL 加 `?debug=1` 开启，关闭用 `?debug=0`；开关状态记在 localStorage，刷新后仍生效。
 *  这是给开发/运维看的技术信息，业务初审人员无需也不应看到。 */
export function isDebugMode(): boolean {
  try {
    const flag = new URLSearchParams(window.location.search).get('debug')
    if (flag === '1' || flag === 'true') localStorage.setItem('debug', '1')
    if (flag === '0' || flag === 'false') localStorage.removeItem('debug')
    return localStorage.getItem('debug') === '1'
  } catch {
    return false
  }
}

// 任务状态文案（按角色区分视角）
// 四态（maker/checker 统一）：待处理 / 智能审核中 / 待复核 / 已完成。
// need_supplement 已废弃（四态设计不再有独立「待补件」），仅为兼容存量数据而保留映射→待处理。
export function statusText(s: string, _role?: string): string {
  const map: Record<string, string> = {
    pending: '待处理',
    ai_reviewing: '智能审核中',
    to_recheck: '待复核',
    need_supplement: '待处理', // 兼容：存量 need_supplement 统一按「待处理」展示
    completed: '已完成',
  }
  return map[s] || s
}

// antd Tag color（替代 Element Plus 的 tag type）
export function statusType(s: string): string {
  const map: Record<string, string> = {
    pending: 'default',
    ai_reviewing: 'processing',
    to_recheck: 'warning',
    need_supplement: 'error',
    completed: 'success',
  }
  return map[s] || 'default'
}

// 规则判定状态
export function checkText(s: string): string {
  return { pass: '通过', fail: '不通过', warn: '提示', skip: '不适用' }[s] || s
}
// antd Tag color
export function checkType(s: string): string {
  return { pass: 'success', fail: 'error', warn: 'warning', skip: 'default' }[s] || 'default'
}

export const DIMENSION_NAME: Record<string, string> = {
  A: '授信层（提款↔FOL）',
  B: '资金拆分（提款↔支付）',
  C: '贸易背景（支付↔外部单据）',
  D: '单据一致性',
  E: '合规与制裁',
  F: '形式与完整性',
}

// 单据类型编码 → 中文标签（与后端 parse_agent 对齐）
export const TYPE_LABEL: Record<string, string> = {
  FACILITY_LETTER: '授信函/贷款合同',
  DRAWDOWN_INSTRUCTION: '提款指令',
  PAYMENT_INSTRUCTION: '支付指令',
  COMMERCIAL_CONTRACT: '商业合同',
  COMMERCIAL_ORDER: '商业订单',
  WAYBILL: '运单/提单',
  CUSTOMS_DECLARATION: '报关单',
  PROFORMA_INVOICE: '形式发票',
}

export function typeLabel(code: string): string {
  return TYPE_LABEL[code] || code
}

/** Build the authenticated original path; never substitute a bundled demo PDF. */
export function documentUrl(pdfFile: string): string {
  if (pdfFile.startsWith('uploads/')) {
    return appPath('/' + pdfFile.split('/').map(encodeURIComponent).join('/'))
  }
  throw new Error('原件路径无效，无法读取；不会使用演示样本替代')
}

/**
 * 审核决定提示。业务审核的未决项与强规则不通过项都必须阻断放行提示，
 * 只按强规则结果判断会让含未决项的初审显示为“可审核通过”。
 */
export function reviewDecisionHint(
  ruleCounts: Record<string, number>,
  reviewPending: number,
): { type: 'success' | 'error'; message: string } {
  if (ruleCounts.fail) {
    return { type: 'error', message: `存在 ${ruleCounts.fail} 项不通过，建议退回要求补件` }
  }
  if (reviewPending > 0) {
    return {
      type: 'error',
      message: `仍有 ${reviewPending} 项未决（解析质量、必填字段与专项检查），未核验前不能归档`,
    }
  }
  return { type: 'success', message: '未发现不通过项，可审核通过' }
}
