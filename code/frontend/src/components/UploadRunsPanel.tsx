import { Alert, Button, Card, Space, Table, Tag } from 'antd'
import { parseRunErrorText, parsingProgressText, uploadExecutionState } from '@/parsing/progress'
import type { ParseRunSummary } from '@/types'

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

function canContinue(run: ParseRunSummary): boolean {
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
  return <Card title="已提交材料的处理进度" size="small" style={{ marginBottom: 16 }}>
    <p className="muted">进度保存在服务器。发起审核的材料受理后即进入任务列表，退出后仍可查看；后台继续解析和初审。</p>
    {failed && <Alert type="error" showIcon message="上传处理记录加载失败"
      description="暂时无法确认材料处理状态，请刷新后查看，勿据此重复上传。"
      action={<Button size="small" onClick={onRefresh}>重新加载处理记录</Button>} style={{ marginBottom: 12 }} />}
    <Table<ParseRunSummary> size="small" rowKey="id" loading={loading} dataSource={failed ? [] : runs}
      pagination={{ defaultPageSize: 5, hideOnSinglePage: true }}
      locale={{ emptyText: failed ? '处理记录暂不可用' : '正在获取处理记录…' }}
      columns={[
        { title: '上传材料', render: (_, run) => run.filenames.filter(Boolean).join('、') || '已提交材料' },
        { title: '处理状态', render: (_, run) => <Space direction="vertical" size={4}>
          <Tag color={['failed', 'interrupted'].includes(uploadExecutionState(run)) ? 'warning' : 'processing'}>{status(run)}</Tag>
          {parseRunErrorText(run) && <span>{parseRunErrorText(run)}</span>}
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
            : !run.task_code && <span className="muted">{actionHint(run)}</span>}
          </Space> },
      ]} />
  </Card>
}
