import { useAuthStore } from '@/stores/auth'
import { appPath } from '@/deployment'

export type RagDocument = {
  id: string
  name?: string
  filename?: string
  state?: string
  status?: string
  stage?: number
  pages?: unknown[]
  [key: string]: unknown
}
export type RagScope = 'business_rules' | 'project_design' | 'law'

export type RagTextPage = { page?: number; text?: string }
function textPages(value: unknown): RagTextPage[] | undefined {
  if (!Array.isArray(value)) return undefined
  return value.filter((item): item is Record<string, unknown> =>
    item !== null && typeof item === 'object' && !Array.isArray(item),
  ).map((item) => ({
    page: typeof item.page === 'number' && Number.isInteger(item.page) && item.page > 0 ? item.page : undefined,
    text: typeof item.text === 'string' ? item.text : undefined,
  }))
}

const base = '/api/assistant/v1/rag'
function headers(json = false): HeadersInit {
  const token = useAuthStore.getState().token
  return { ...(json ? { 'Content-Type': 'application/json' } : {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) }
}
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(appPath(url), init)
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(body.detail || `知识库请求失败（${response.status}）`)
  }
  return response.json() as Promise<T>
}
export const ragApi = {
  async documents(): Promise<RagDocument[]> {
    const result = await request<unknown>(`${base}/documents`, { headers: headers() })
    if (!result || typeof result !== 'object' || !('documents' in result) || !Array.isArray(result.documents)) {
      throw new Error('知识库返回的文档列表格式无效，无法确认是否存在文档')
    }
    return result.documents
  },
  upload(file: File, scope = 'business_rules') {
    const body = new FormData(); body.append('file', file); body.append('scope', scope)
    return request<{ document: RagDocument; status_url?: string }>(`${base}/documents`, { method: 'POST', headers: headers(), body })
  },
  document(id: string) { return request<RagDocument>(`${base}/documents/${encodeURIComponent(id)}`, { headers: headers() }) },
  async quality(id: string) {
    const result = await request<{ document: RagDocument; pages?: unknown[] }>(`${base}/documents/${encodeURIComponent(id)}/quality`, { headers: headers() })
    return { ...result, pages: textPages(result.pages) }
  },
  async content(id: string) {
    const result = await request<{ pages?: unknown[]; chunks?: unknown[] }>(`${base}/documents/${encodeURIComponent(id)}/content`, { headers: headers() })
    return { ...result, pages: textPages(result.pages) }
  },
  async source(id: string): Promise<Blob> {
    const response = await fetch(appPath(`${base}/documents/${encodeURIComponent(id)}/source`), { headers: headers() })
    if (!response.ok) throw new Error(`原件读取失败（${response.status}）`)
    return response.blob()
  },
  retrieval(query: string, scope: RagScope = 'business_rules') {
    return request<{ sources: Array<Record<string, unknown>>; evidence_status: string; warnings?: string[] }>(`${base}/retrievals`, {
      method: 'POST', headers: headers(true), body: JSON.stringify({ query, scope, top_k: 6 }),
    })
  },
}
