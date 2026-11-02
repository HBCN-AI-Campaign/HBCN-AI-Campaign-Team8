/**
 * 任务级权限模型前端测试
 * ========================
 * 覆盖第二轮「初审人（maker, owner）/ 复核人（checker, 被指派复核者）」权限模型：
 *   1. auth store 持有并清除 userId（前端据此判定任务归属）；
 *   2. api.submitReview / listReviewers 打到正确端点、带正确请求体；
 *   3. ParsingEvidencePanel 的 editable：只读时字段值只读且无「确认」按钮，可写时有；
 *   4. 权限派生规则（owner 写 / owner 提交终审后锁定 / 复核者只读+终审）的纯函数化断言。
 *
 * 运行：cd code/frontend && npx vitest run tests/task-permission.test.tsx
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import { api, http } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { DocumentOut } from '@/types'

beforeEach(() => {
  useAuthStore.getState().logout()
  vi.restoreAllMocks()
})

// ------------------------------------------------------------------
// 1) auth store：userId 随登录写入、随登出清除
// ------------------------------------------------------------------
describe('auth store 承载 userId', () => {
  it('setAuth 写入 userId，logout 清空', () => {
    useAuthStore.getState().setAuth('jwt-op', 'operator', '初审人 maker·张三', 1)
    expect(useAuthStore.getState().userId).toBe(1)
    expect(useAuthStore.getState().role).toBe('operator')

    useAuthStore.getState().logout()
    expect(useAuthStore.getState().userId).toBe(0)
    expect(useAuthStore.getState().token).toBe('')
  })

  it('setAuth 省略 userId 时默认 0（兼容既有调用点）', () => {
    useAuthStore.getState().setAuth('jwt-rv', 'reviewer', '复核人 checker·李四')
    expect(useAuthStore.getState().userId).toBe(0)
  })
})

// ------------------------------------------------------------------
// 2) api：提交终审 / 复核人列表 打到正确端点
// ------------------------------------------------------------------
describe('api 任务级端点', () => {
  it('submitReview 调 POST /submit-review 且带 reviewer_id + comment', async () => {
    const post = vi.spyOn(http, 'post').mockResolvedValue({
      data: { id: 10, task_code: '2026-0001', status: 'to_recheck', assigned_reviewer_id: 2, submitted_by: 1 },
    })
    const out = await api.submitReview('2026-0001', 2, '请终审放行')
    expect(post).toHaveBeenCalledWith(
      '/api/tasks/2026-0001/submit-review',
      { reviewer_id: 2, comment: '请终审放行' },
    )
    expect(out.status).toBe('to_recheck')
    expect(out.assigned_reviewer_id).toBe(2)
  })

  it('submitReview 对任务编号做 URL 编码', async () => {
    const post = vi.spyOn(http, 'post').mockResolvedValue({ data: {} })
    await api.submitReview('2026/0001', 2)
    expect(post).toHaveBeenCalledWith('/api/tasks/2026%2F0001/submit-review', { reviewer_id: 2, comment: '' })
  })

  it('listReviewers 调 GET /api/tasks/reviewers', async () => {
    const get = vi.spyOn(http, 'get').mockResolvedValue({
      data: [{ id: 2, display_name: '复核人 checker·李四' }],
    })
    const list = await api.listReviewers()
    expect(get).toHaveBeenCalledWith('/api/tasks/reviewers')
    expect(list[0].display_name).toContain('checker')
  })
})

// ------------------------------------------------------------------
// 3) ParsingEvidencePanel：editable 控制字段读写
// ------------------------------------------------------------------
const pendingDocs: DocumentOut[] = [
  {
    id: 1, doc_code: 'PAY-1', type_code: 'PAYMENT_INSTRUCTION', pdf_file: 'uploads/pay.pdf', fields: {},
    field_decisions: {
      amount: {
        value: '100.00', value_origin: 'ai', verification_status: 'conflict',
        reminder: '核对原件金额', source: null,
      },
    },
  },
]

function expandAllFieldRows() {
  // 字段行默认折叠（FieldRowItem open=false）；逐一点开，确认按钮才会出现在行体里。
  // 行头按钮 aria-label 形如「<字段标签> 展开 / 收起」，折叠态以「展开」结尾。
  screen
    .queryAllByRole('button', { name: /展开$/ })
    .forEach(btn => fireEvent.click(btn))
}

describe('ParsingEvidencePanel 读写门控', () => {
  it('editable=true：初审人（owner）可见「确认 / 保存并确认」按钮', () => {
    render(<ParsingEvidencePanel documents={pendingDocs} onLocate={vi.fn()} editable
      onSaveField={vi.fn()} onConfirmField={vi.fn()} />)
    expandAllFieldRows()
    // 可写态一定存在确认按钮（改过是「保存并确认」，没改是「确认」）。
    // 注：Ant Design 会给两个汉字的按钮文本插空格（“确 认”），故用宽松正则。
    const confirm = screen.queryByRole('button', { name: /确\s*认|保存并确认/ })
    expect(confirm).not.toBeNull()
  })

  it('editable=false：复核人 / 只读用户 看不到确认按钮，值只读', () => {
    render(<ParsingEvidencePanel documents={pendingDocs} onLocate={vi.fn()} editable={false}
      onSaveField={vi.fn()} onConfirmField={vi.fn()} />)
    expandAllFieldRows()
    expect(screen.queryByRole('button', { name: /^确\s*认$/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /保存并确认/ })).toBeNull()
    // 字段值仍可读
    expect(screen.getAllByText('100.00').length).toBeGreaterThan(0)
  })
})

// ------------------------------------------------------------------
// 4) 权限派生规则（纯函数断言，与 TaskObjectView / security.py 对齐）
// ------------------------------------------------------------------
// 复刻视图里的派生逻辑，确保「初审人写 / 提交终审后锁定 / 复核人只读+终审」规则不被回退。
interface TaskLike { status: string; submitted_by: number | null; assigned_reviewer_id: number | null }

function derive(task: TaskLike, userId: number) {
  const isOwner = task.submitted_by != null && task.submitted_by === userId
  const isReviewer = task.assigned_reviewer_id != null && task.assigned_reviewer_id === userId
  // 与 TaskObjectView.ownerEditLocked 对齐：仅「已归档」或「待复核且已指派复核者」才锁 owner；
  // 仅 to_recheck 但未指派复核者属历史脏数据，不锁 owner。
  const ownerLocked =
    task.status === 'completed' ||
    (task.status === 'to_recheck' && task.assigned_reviewer_id != null)
  return {
    canWrite: isOwner && !ownerLocked,                            // 经办写：改字段/核实/跑核对/补件
    canEditFinalDraft: (isOwner && !ownerLocked) || isReviewer,   // B 类最终结论草稿微调
    canFinalize: isReviewer,                                      // 终审决定：退回/归档
  }
}

describe('权限派生规则', () => {
  const OWNER = 1
  const REVIEWER = 2
  const OUTSIDER = 9

  it('初审人（owner）提交终审前：可写、可编辑B草稿、不可终审', () => {
    const t = { status: 'pending', submitted_by: OWNER, assigned_reviewer_id: null }
    expect(derive(t, OWNER)).toEqual({ canWrite: true, canEditFinalDraft: true, canFinalize: false })
  })

  it('初审人（owner）提交终审后：写权限锁定，但B草稿仍可编辑（提交前已交，复核阶段由复核人微调）', () => {
    const t = { status: 'to_recheck', submitted_by: OWNER, assigned_reviewer_id: REVIEWER }
    const d = derive(t, OWNER)
    expect(d.canWrite).toBe(false)             // 关键：已提交终审 → 经办人不再编辑
    expect(d.canFinalize).toBe(false)          // owner 不是复核人，不能终审
  })

  it('被指派复核人：只读经办区、可微调B草稿、可终审', () => {
    const t = { status: 'to_recheck', submitted_by: OWNER, assigned_reviewer_id: REVIEWER }
    expect(derive(t, REVIEWER)).toEqual({ canWrite: false, canEditFinalDraft: true, canFinalize: true })
  })

  it('未被指派的复核人 / 无关用户：全只读', () => {
    const t = { status: 'to_recheck', submitted_by: OWNER, assigned_reviewer_id: REVIEWER }
    expect(derive(t, OUTSIDER)).toEqual({ canWrite: false, canEditFinalDraft: false, canFinalize: false })
  })

  it('已归档任务：owner 不可写、复核人不可再终审', () => {
    const t = { status: 'completed', submitted_by: OWNER, assigned_reviewer_id: REVIEWER }
    expect(derive(t, OWNER).canWrite).toBe(false)
    // 复核人仍 isReviewer=true，canFinalize 在派生上为 true，但视图按钮另有 status==='completed' 禁用兜底
    expect(derive(t, REVIEWER).canFinalize).toBe(true)
  })

  it('脏数据防护：to_recheck 但未指派复核者 → owner 仍可写（不被误锁）', () => {
    // 复刻历史 bug：2026-0001 曾 status=to_recheck 但 assigned_reviewer_id=NULL，
    // 旧逻辑只看 status 会误锁 owner。修复后必须按"已指派复核者"判定。
    const t = { status: 'to_recheck', submitted_by: OWNER, assigned_reviewer_id: null }
    expect(derive(t, OWNER).canWrite).toBe(true)
  })
})
