import { http } from '@/api'

export interface ReportOperationRecord {
  event_id: number
  actor_id: number
  created_at: string
  schema: 'report-operations/1'
  scope: { finding_ids: string[]; subject_id: string | null; payment_id: string | null }
  response_text: string
  needs_follow_up: boolean | null
  follow_up_text: string
  origin: 'manual'
  supersedes_event_id: number | null
  input_hash: string
}
export interface ReportOperationsSnapshot { run_id: number; records: ReportOperationRecord[] }
export interface SaveReportOperation {
  expected_run_id: number
  expected_input_hash: string
  expected_event_id: number | null
  finding_ids: string[]
  subject_id: string | null
  payment_id: string | null
  response_text: string
  needs_follow_up: boolean | null
  follow_up_text: string
}

const path = (code: string) => `/api/tasks/${encodeURIComponent(code)}/business-review/operations`
export const reportOperationsApi = {
  get: (code: string, runId: number) => http.get<ReportOperationsSnapshot>(path(code), { params: { run_id: runId } })
    .then(response => response.data),
  save: (code: string, input: SaveReportOperation) => http.post<ReportOperationsSnapshot>(path(code), input)
    .then(response => response.data),
}
