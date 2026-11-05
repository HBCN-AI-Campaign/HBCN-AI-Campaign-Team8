import { http } from '@/api'
import type { TaskOut } from '@/types'
import { statusText } from '@/utils'

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** Authenticated real endpoint; mounting the new backend router is required. */
export async function downloadSupportingMaterialsExcel(taskCode: string): Promise<void> {
  try {
    const response = await http.get<Blob>(`/api/tasks/${encodeURIComponent(taskCode)}/supporting-materials.xlsx`, {
      // Match the existing report download contract: wait for the requested
      // server export instead of reporting failure while it is still producing it.
      responseType: 'blob', timeout: 0,
    })
    if (!response.data.size || !String(response.headers['content-type']).includes('spreadsheetml.sheet')) {
      throw new Error('接口未返回材料明细 Excel，请检查导出服务是否已加载。')
    }
    const safe = taskCode.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
    download(response.data, `支持性材料明细-${safe}.xlsx`)
  } catch (cause) {
    const blob = (cause as { response?: { data?: unknown } })?.response?.data
    if (blob instanceof Blob) {
      const raw = await blob.text()
      let detail: unknown
      try { detail = JSON.parse(raw).detail } catch { /* non-JSON proxy failure */ }
      if (typeof detail === 'string') throw new Error(detail)
    }
    throw cause
  }
}

function csvCell(value: unknown): string {
  let content = value == null ? '' : String(value)
  // Untrusted customer names/identifiers are text, never spreadsheet formulas.
  if (/^[\s]*[=+@-]/.test(content)) content = "'" + content
  return `"${content.replace(/"/g, '""')}"`
}

/** Exports all rows in the already applied tab/search filter, across pagination. */
export function taskListCsv(rows: TaskOut[]): string {
  const header = ['申请编号', '客户号', '客户名称', '借款人', '贷款合同号', '提款币种', '提款金额', '流程状态', '提交时间']
  const body = rows.map(row => [row.task_code, row.customer_no, row.customer_name, row.borrower,
    (row.loan_contract_numbers ?? []).join('；'), row.drawdown_currency, row.drawdown_amount,
    statusText(row.status), row.created_at])
  return '\ufeff' + [header, ...body].map(row => row.map(csvCell).join(',')).join('\r\n')
}

export function downloadFilteredTaskList(rows: TaskOut[]): void {
  const today = new Date().toLocaleDateString('sv-SE')
  download(new Blob([taskListCsv(rows)], { type: 'text/csv;charset=utf-8' }), `当前筛选任务清单-${today}.csv`)
}
