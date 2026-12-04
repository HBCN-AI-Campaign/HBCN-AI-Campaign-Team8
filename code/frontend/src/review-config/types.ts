export interface ReviewConfig {
  document_types?: Array<{ code: string; label: string; fields?: Array<{ key: string; label: string }> }>
  review_kind?: 'guarantee' | 'general'
  rule_set_id: string
  assistant_fill_enabled: boolean
  privacy_enabled: boolean
}

export interface RuleSet {
  id: string
  name: string
  business_stage: string
  enabled: boolean
  version: number
  definition: {
    document_types?: Array<{ code: string; label: string; fields?: Array<{ key: string; label: string }> }>
    rules?: unknown[]
    sources?: unknown[]
  }
}

export const defaultReviewConfig: ReviewConfig = {
  rule_set_id: 'disbursement', assistant_fill_enabled: false, privacy_enabled: false,
}

export const isGuaranteeSet = (id?: string, kind?: 'guarantee' | 'general') => kind != null
  ? kind === 'guarantee' : id === 'guarantee_corporate' || id === 'guarantee_personal'

export interface GuaranteeSubject {
  id: string
  name: string
  role: 'corporate_guarantee' | 'personal_guarantee'
  document_ids: number[]
  aliases?: string[]
}

export interface SubjectGroups {
  subjects: GuaranteeSubject[]
  shared_document_ids: number[]
  source?: string
  confirmed?: boolean
  reminder?: string | string[]
  available_documents?: Array<{ id: number; doc_code: string; type_code: string; label: string }>
}
