import { Alert, Button, Card, Space, Table, Tag } from 'antd'
import { parseRunErrorText, parsingProgressText, uploadExecutionState } from '@/parsing/progress'
import type { ParseRunSummary } from '@/types'
import ExecutionProgress from './ExecutionProgress'

interface Props {
  runs: ParseRunSummary[]
  isOperator: boolean
  loading: boolean
  failed: boolean
  resuming: string
  onRefresh: () => void
  onContinue: (id: string) => void
  onOpen: (code: string) => void
  onInspect: (id: string) => void
}

function status(run: ParseRunSummary): string {
  const execution = run.task_execution ?? run.execution
  if (execution) {
    const stage = { parse: '解析', submit: '保存任务', review: '初审', refresh: '更新解析' }[execution.stage]
    const state = { queued: '已排队', running: '进行中', completed: '已完成', failed: '失败', interrupted: '已中断' }[execution.status]
    return `${stage}${state}`
  }
  if (run.task_state === 'queued') return '已排队，等待后台处理'
  if (run.task_state === 'running') return '正在保存任务并执行首次初审'
  if (run.task_state === 'failed') return '任务处理失败，解析结果已保留'
  if (run.task_state === 'interrupted') return '任务处理已中断，解析结果已保留'
  if (run.task_code) return '任务已保存'
  if (run.state === 'queued') return '已排队，等待后台处理'
  if (run.state === 'completed') return '解析已完成，待保存任务'
  if (run.state === 'failed') return '解析未完成'
  if (run.state === 'interrupted') return '解析已中断，原件已保留'
  return parsingProgressText(run)
}

function needsDocumentType(run: ParseRunSummary): boolean {
  return ['failed', 'interrupted'].includes(uploadExecutionState(run))
    && (run.task_error_code === 'DOCUMENT_TYPE_UNRESOLVED'
      || parseRunErrorText(run).includes('DOCUMENT_TYPE_UNRESOLVED'))
}

function canContinue(run: ParseRunSummary): boolean {
  if (needsDocumentType(run)) return false
  const execution = run.task_execution ?? run.execution
  if (execution) return execution.retryable
    || (execution.stage === 'parse' && execution.status === 'completed' && !run.task_execution)
  return run.state === 'completed' && !['queued', 'running'].includes(run.task_state ?? '')
}

function actionHint(run: ParseRunSummary): string {
  switch (uploadExecutionState(run)) {
    case 'queued': return '已排队，等待后台处理'
    case 'running': return '后台正在处理，无需重复提交'
    case 'failed': return '处理失败，请经办人查看具体原因后处理'
    case 'interrupted': return '处理已中断，请经办人查看具体原因后处理'
    default: return '解析已完成，等待经办人保存任务'
  }
}

export default function UploadRunsPanel(props: Props) {
  const { runs, isOperator, loading, failed, resuming, onRefresh, onContinue, onOpen, onInspect } = props
  if (!loading && !failed && !runs.length) return null
  return <Card title={<span title="进度保存在服务器，退出页面后后台仍可继续处理。">材料处理进度</span>} size="small" style={{ marginBottom: 16 }}>
    {failed && <Alert type="error" showIcon message="上传处理记录加载失败"
      description="暂时无法确认材料处理状态，请刷新后查看，勿据此重复上传。"
      action={<Button size="small" onClick={onRefresh}>重新加载处理记录</Button>} style={{ marginBottom: 12 }} />}
    <Table<ParseRunSummary> size="small" rowKey="id" loading={loading} dataSource={failed ? [] : runs}
      pagination={{ defaultPageSize: 5, hideOnSinglePage: true }}
      locale={{ emptyText: failed ? '处理记录暂不可用' : '正在获取处理记录…' }}
      columns={[
        { title: '上传材料', render: (_, run) => run.filenames.filter(Boolean).join('、') || '已提交材料' },
        { title: '处理状态', render: (_, run) => <Space direction="vertical" size={8}>
          <Tag color={['failed', 'interrupted'].includes(uploadExecutionState(run)) ? 'warning' : 'processing'}>{status(run)}</Tag>
          {(run.task_execution ?? run.execution)?.progress &&
            <ExecutionProgress execution={(run.task_execution ?? run.execution)!} />}
          {needsDocumentType(run)
            ? <span className="muted">请在新建任务中重新上传材料，并在“文件类别”中确认提示文件的类别；可用解析缓存会继续复用。</span>
            : (run.task_execution ?? run.execution)?.recovery_pending
            ? <span className="muted">等待后台恢复，无需重复提交</span>
            : run.task_code && ['failed', 'interrupted'].includes(uploadExecutionState(run))
              && <span className="muted">{canContinue(run) ? '查看原因后重试，无需重复上传' : '请查看原因及任务详情'}</span>}
          {parseRunErrorText(run) && <details style={{ fontSize: 12 }}><summary style={{ cursor: 'pointer', color: 'var(--blue)' }}>{['failed', 'interrupted'].includes(uploadExecutionState(run)) ? '错误详情' : '处理详情'}</summary>
            <p style={{ maxWidth: 520, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', margin: '6px 0' }}>{parseRunErrorText(run)}</p>
          </details>}
        </Space> },
        { title: '操作', render: (_, run) => <Space>
          {run.task_code && <Button type="link" onClick={() => onOpen(run.task_code!)}>查看任务</Button>}
          {isOperator && canContinue(run)
            && (!run.task_code || (run.task_execution ?? run.execution)?.retryable)
            ? <>
              <Button size="small" loading={resuming === run.id} disabled={!!resuming}
                onClick={() => onContinue(run.id)}>{(run.task_execution ?? run.execution)?.stage === 'parse'
                  && ['failed', 'interrupted'].includes(uploadExecutionState(run)) ? '重试解析'
                    : run.task_code && (run.task_execution ?? run.execution)?.retryable
                      ? { parse: '重试解析', submit: '重试保存', review: '重试初审', refresh: '重试更新解析' }[(run.task_execution ?? run.execution)!.stage]
                      : '继续保存'}</Button>
              {!run.create_task && !run.task_code && <Button type="link" onClick={() => onInspect(run.id)}>查看识别结果</Button>}
            </>
            : !run.task_code && !needsDocumentType(run) && <span className="muted">{actionHint(run)}</span>}
          </Space> },
      ]} />
  </Card>
}
