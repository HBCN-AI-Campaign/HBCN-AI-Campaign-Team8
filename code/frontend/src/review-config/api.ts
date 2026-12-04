import { http } from '@/api'
import type { RuleRevision } from '@/views/settings/ruleSettingsApi'
import type { ReviewConfig, RuleSet, SubjectGroups } from './types'

const taskPath = (code: string) => `/api/tasks/${encodeURIComponent(code)}`
export const reviewConfigApi = {
  async ruleSets(): Promise<{ items: RuleSet[]; can_edit: boolean }> {
    return (await http.get('/api/settings/rule-sets')).data
  },
  async createSet(input: { id: string; name: string; business_stage: string }): Promise<RuleSet> {
    return (await http.post('/api/settings/rule-sets', input)).data
  },
  async importTeam9(): Promise<{ items: RuleSet[]; imported_rule_count: number }> {
    return (await http.post('/api/settings/rule-sets/import-team9', {})).data
  },
  async createRule(input: { rule_id: string; rule_set_id: string; title: string; description: string;
    ai_prompt: string; importance: 'high' | 'medium' | 'low'; dependencies: Array<{ document_type: string; field_key: string }>; enabled: boolean }): Promise<RuleRevision> {
    return (await http.post('/api/settings/rules', input)).data
  },
  async get(code: string): Promise<ReviewConfig> {
    return (await http.get(`${taskPath(code)}/review-config`)).data
  },
  async save(code: string, input: Partial<ReviewConfig>): Promise<ReviewConfig> {
    return (await http.patch(`${taskPath(code)}/review-config`, input)).data
  },
  async subjects(code: string): Promise<SubjectGroups> {
    return (await http.get(`${taskPath(code)}/subjects`)).data
  },
  async saveSubjects(code: string, input: SubjectGroups): Promise<SubjectGroups> {
    return (await http.put(`${taskPath(code)}/subjects`, { subjects: input.subjects, shared_document_ids: input.shared_document_ids })).data
  },
}
