import { http } from '@/api'
import type { TaskMailExpected, TaskMailSave, TaskMailSnapshot, TaskMailVersion } from './taskMailTypes'

const path = (code: string) => `/api/tasks/${encodeURIComponent(code)}/mail`
export const taskMailApi = {
  get: (code: string) => http.get<TaskMailSnapshot>(path(code)).then(response => response.data),
  save: (code: string, input: TaskMailSave) => http.put<TaskMailSnapshot>(path(code), input).then(response => response.data),
  sync: (code: string, input: TaskMailExpected) => http.post<TaskMailSnapshot>(`${path(code)}/sync`, input,
    { timeout: 0 }).then(response => response.data),
  review: (code: string, input: { expected_version_id: number; expected_review_run_id: number; findings_hash: string }) =>
    http.post<TaskMailSnapshot>(`${path(code)}/review`, input).then(response => response.data),
  version: (code: string, id: number) => http.get<TaskMailVersion>(`${path(code)}/versions/${id}`).then(response => response.data),
}
