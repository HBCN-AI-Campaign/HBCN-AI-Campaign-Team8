export type AssistantRole = 'user' | 'assistant'

export interface AssistantTurnOptions {
  source_policy: 'auto' | 'knowledge_only'
  knowledge_scope?: 'all' | 'law' | 'business_rules' | 'project_design'
}

export interface AssistantSession {
  id: number
  title: string
  task_code?: string | null
  message_count: number
  updated_at: string
  owner_id?: number
  shared?: boolean
  knowledge_libraries?: Array<'personal' | 'shared'>
  can_manage?: boolean
}

export interface AssistantStep {
  key: string
  label: string
  detail?: string
  status: 'running' | 'completed' | 'error'
  skill_id?: string
  version?: string
  content_hash?: string
  source?: 'project' | 'personal'
}

export interface AssistantCitation {
  id: string
  label: string
  source: string
  detail?: string
  page?: number | null
  status?: 'pass' | 'fail' | 'warn'
  reference_id?: string
  source_id?: string
  doc_code?: string
  document_id?: string
  chunk_id?: string
  source_url?: string
  reader_url?: string
  pdf_file?: string
}

export interface AssistantMessage {
  task_code?: string | null
  id: number | string
  role: AssistantRole
  content: string
  status: string
  steps: AssistantStep[]
  citations: AssistantCitation[]
  created_at?: string
  streaming?: boolean
  author_id?: number | null
  author_name?: string
  failure_message?: string
  run_id?: string | null
}

export interface AssistantSessionDetail extends AssistantSession {
  messages: AssistantMessage[]
  runs?: import('./collaboration').Run[]
  event_cursor?: number
  active_run?: import('./collaboration').Run | null
  membership_events?: MembershipEvent[]
}

export interface MembershipEvent {
  id: number
  event: 'members_changed'
  action: 'joined' | 'removed'
  subject_id: number
  subject_name: string
  actor_id: number
  created_at: string
}

export interface AssistantTaskOption {
  id: number
  task_code: string
  borrower: string
  status: string
}

export interface AssistantCapabilities {
  sdk: string
  configured: boolean
  model?: string | null
  rag_available: boolean
  personal_rag_available?: boolean
  shared_rag_available?: boolean
  supports_stream: boolean
  message: string
}

export interface AssistantToolActivity {
  name: string
  status: 'running' | 'completed' | 'error'
  result_count?: number
}

export interface AssistantSkill {
  id: string
  name: string
  desc: string
  version: string
  owner: string
  license: string
  permissions: string[]
  is_custom?: boolean
  editable?: boolean
  revision?: number | null
  category?: 'office' | 'review'
  order?: number
  reference_url?: string | null
}

export interface AssistantStreamEvent {
  status?: string
  event: string
  run?: import('./collaboration').Run
  message_id?: string
  task_code?: string | null
  delta?: string
  step?: AssistantStep
  citations?: AssistantCitation[]
  tool?: AssistantToolActivity
  message?: AssistantMessage
  error_message?: string
}
