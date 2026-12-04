import { useEffect, useState } from 'react'
import { Alert, Typography } from 'antd'
import type { ExecutionInfo } from '@/types'

function elapsedTime(start: string, now: number) {
  const since = Date.parse(start)
  if (!Number.isFinite(since)) return null
  const seconds = Math.max(0, Math.floor((now - since) / 1000))
  return `${Math.floor(seconds / 60)}分${String(seconds % 60).padStart(2, '0')}秒`
}

/** Timers measure elapsed time only. Work counts and descriptions come from the server. */
export default function ExecutionProgress({ execution, readError = false, materialLabel = name => name, compact = false }: {
  execution: ExecutionInfo; readError?: boolean; materialLabel?: (name: string) => string; compact?: boolean
}) {
  const [now, setNow] = useState(Date.now())
  const progress = execution.progress
  const recovering = execution.recovery_pending === true
  const active = recovering || ['queued', 'running'].includes(execution.status)
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [active])
  if (!active) return null
  const elapsed = progress && elapsedTime(progress.started_at, now)
  const update = progress && Date.parse(progress.updated_at)
  const fieldGroups = progress?.phase === 'field_resolution_groups'
  const unit = fieldGroups ? '组字段整理' : execution.stage === 'parse' ? '份文件' : '个审核批次'
  const showCount = progress?.total != null && progress.total > 0 && progress.completed != null
  const label = recovering ? '等待后台恢复，无需重复提交' : execution.status === 'queued' ? '已排队，等待后台处理'
    : progress?.label || ({ parse: '正在解析材料', submit: '正在保存解析结果', review: '正在审核材料', refresh: '正在更新解析' }[execution.stage])
  if (compact) return <details className="execution-progress-compact">
    <summary><span>{recovering ? '等待后台恢复' : execution.status === 'queued' ? '已排队' : ({ parse: '正在解析材料', submit: '正在保存任务', review: '正在审核材料', refresh: '正在更新解析' }[execution.stage])}</span>
      {showCount && <span>已完成 {progress.completed}／{progress.total} {unit}</span>}
      {elapsed && <span>已用时 {elapsed}</span>}{readError && <span>进度暂未更新</span>}</summary>
    <div className="execution-progress-detail">
      {!!progress?.active?.length && progress.active.map(item => <div key={item.id}>正在处理：{item.label}{!!item.materials?.length && ` · ${item.materials.map(materialLabel).join('、')}`}</div>)}
      {progress?.last_completed && <div>最近完成：{progress.last_completed.label}</div>}
      {progress?.label && <div>{progress.label}</div>}
    </div>
  </details>
  return <Alert type="info" showIcon style={{ marginBottom: 12 }} message={label}
    description={<div aria-label="执行进度" style={{ fontSize: 13 }}>
      {showCount && <div>{execution.stage === 'parse' && !fieldGroups ? '已处理' : '已完成'} {progress.completed}／{progress.total} {unit}</div>}
      {!!progress?.active?.length && <div style={{ marginTop: 4 }}>
        {progress.active.map(item => <div key={item.id}>
          {recovering ? '上次处理中' : '正在处理'}：{item.label}{!!item.materials?.length && ` · ${item.materials.map(materialLabel).join('、')}`}
        </div>)}
      </div>}
      {progress?.last_completed && <div style={{ marginTop: 4 }}>最近完成：{progress.last_completed.label}
        {!!progress.last_completed.materials?.length && ` · ${progress.last_completed.materials.map(materialLabel).join('、')}`}</div>}
      <Typography.Text type="secondary" style={{ display: 'block', marginTop: 6, fontSize: 12 }}>
        {elapsed && `已用时 ${elapsed} · `}
        {update != null && Number.isFinite(update)
          ? `进度更新于 ${new Date(update).toLocaleTimeString('zh-CN', { hour12: false })} · ` : ''}
        {readError ? '进度暂时未更新，显示上次记录' : '进度自动更新'}
        {execution.stage === 'review' && '，本轮结论将在全部完成后统一更新'}
      </Typography.Text>
    </div>} />
}
