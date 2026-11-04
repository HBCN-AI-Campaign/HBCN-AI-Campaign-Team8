export interface TaskMailReviewRecord {
  id: number; version_id: number; review_run_id: number; actor_id: number; created_at: string
  input_hash: string; findings_hash: string
}
export interface TaskMailVersionInfo {
  id: number; task_id: number; parent_version_id: number | null; review_run_id: number | null
  input_hash: string | null; findings_hash: string | null; origin: 'maker' | 'ai_sync'
  actor_id: number | null; changes_summary: string; created_at: string; language: 'zh' | 'en'
}
export interface TaskMailContent {
  recipient: string; subject: string; body: string; language: 'zh' | 'en'
}
export interface TaskMailVersion extends TaskMailVersionInfo, TaskMailContent {
  reviews?: TaskMailReviewRecord[]
}
export interface TaskMailSnapshot {
  current: TaskMailVersion | null; versions: TaskMailVersionInfo[]
  current_review: { run_id: number | null; input_hash: string | null; findings_hash: string | null; is_current: boolean }
  task_input_hash: string; sync_status: 'synced' | 'not_synced' | 'failed'; sync_error: string | null
  reviewed: boolean; review_record: TaskMailReviewRecord | null; can_edit: boolean; can_review: boolean
}
export interface TaskMailExpected {
  expected_version_id: number | null; expected_review_run_id: number | null; expected_task_input_hash: string
}
export type TaskMailSave = TaskMailExpected & TaskMailContent

export function taskMailExpected(snapshot: TaskMailSnapshot): TaskMailExpected {
  return { expected_version_id: snapshot.current?.id ?? null,
    expected_review_run_id: snapshot.current_review.run_id, expected_task_input_hash: snapshot.task_input_hash }
}
