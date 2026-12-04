import { http } from '@/api'
import { ragApi } from '@/assistant/ragApi'

export type RuleImportance = 'high' | 'medium' | 'low'
export interface RuleDependency { document_type: string; field_key: string }
export interface RuleDataDependency {
  library?: 'shared' | 'personal'
  owner_id?: number | null
  document_id: string
  content_sha256: string
  purpose?: string
  applicability?: string
}
export interface SharedDataDocument {
  library?: 'shared' | 'personal'
  document_id: string
  content_sha256: string
  title: string
  status: 'published' | string
  source_kind?: string
  origin?: string
  retrievable?: boolean
  state?: string
}
export interface RuleField extends RuleDependency { document_label: string; field_label: string }
export interface RuleRevision {
  rule_set_id?: string
  rule_id: string
  rule_no: number
  sub_no: number
  title: string
  category: string
  description: string
  ai_prompt: string
  dependencies: RuleDependency[]
  data_dependencies?: RuleDataDependency[]
  dependency_note?: string
  unresolved_references?: RuleDependency[]
  importance: RuleImportance
  enabled: boolean
  execution_kind: string
  deterministic_notice: string
  source_mapping: Record<string, unknown>
  implementation?: { file: string; class_name: string; sha256: string; code: string }
  version: number
  content_hash: string
  audit: {
    actor_id: number | null
    actor_name: string
    action: string
    previous_version: number | null
    reason: string
    created_at: string | null
  }
}
export interface RuleEdit {
  expected_version: number
  description: string
  ai_prompt: string
  dependencies: RuleDependency[]
  data_dependencies: RuleDataDependency[]
  importance: RuleImportance
  enabled: boolean
  reason: string
}
export interface RuleList {
  items: RuleRevision[]
  count: number
  group_count: number
  can_edit: boolean
  save_reexecutes_tasks: false
}

const base = '/api/settings/rules'
const path = (id: string) => `${base}/${encodeURIComponent(id)}`
export const ruleSettingsApi = {
  async delete(id: string, version: number): Promise<void> {
    await http.delete(path(id), { params: { expected_version: version } })
  },
  async list(ruleSetId?: string): Promise<RuleList> {
    return (await http.get<RuleList>(base, ruleSetId ? { params: { rule_set_id: ruleSetId } } : undefined)).data
  },
  async fields(ruleSetId?: string): Promise<RuleField[]> {
    return (await http.get<{ items: RuleField[] }>(`${base}/fields`, ruleSetId ? { params: { rule_set_id: ruleSetId } } : undefined)).data.items
  },
  async sharedDocuments(): Promise<SharedDataDocument[]> {
    const [shared, personal] = await Promise.all([
      http.get<{ documents: SharedDataDocument[] }>('/api/assistant/v1/rag/library/documents'), ragApi.documents(),
    ])
    return [...shared.data.documents.map(row => ({...row, library: 'shared' as const})),
      ...personal.map(row => ({document_id: row.id, content_sha256: row.sha256 || '',
        title: row.name || row.filename || row.id, library: 'personal' as const,
        status: row.retrievable === true ? 'published' : 'unavailable',
        retrievable: row.retrievable, state: row.state}))]
  },
  async get(id: string): Promise<RuleRevision> { return (await http.get<RuleRevision>(path(id))).data },
  async history(id: string): Promise<RuleRevision[]> {
    return (await http.get<{ items: RuleRevision[] }>(`${path(id)}/versions`)).data.items
  },
  async version(id: string, version: number): Promise<RuleRevision> {
    return (await http.get<RuleRevision>(`${path(id)}/versions/${version}`)).data
  },
  async save(id: string, payload: RuleEdit): Promise<RuleRevision> {
    return (await http.post<RuleRevision>(`${path(id)}/versions`, payload)).data
  },
}
