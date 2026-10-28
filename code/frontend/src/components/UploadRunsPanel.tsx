import { Alert, Button, Card, Space, Table, Tag } from 'antd'
import { parsingProgressText } from '@/parsing/progress'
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
  if (run.task_code) return '任务已保存'
  if (run.task_state === 'queued') return '等待保存任务和首次初审'
  if (run.task_state === 'running') return '正在保存任务并执行首次初审'
  if (run.task_state === 'failed') return '任务保存未完成，解析结果已保留'
  if (run.task_state === 'interrupted') return '任务保存已中断，解析结果已保留'
  if (run.state === 'completed') return '解析已完成，待保存任务'
  if (run.state === 'failed') return '解析未完成'
  if (run.state === 'interrupted') return '解析已中断，原件已保留'
  return parsingProgressText(run)
}

export default function UploadRunsPanel(props: Props) {
  const { runs, isOperator, loading, failed, resuming, onRefresh, onContinue, onOpen, onInspect } = props
  if (!loading && !failed && !runs.length) return null
  return <Card title="已提交材料的处理进度" size="small" style={{ marginBottom: 16 }}>
    <p className="muted">进度保存在服务器。退出后仍可查看；任务保存后会进入下方审核任务列表。</p>
    {failed && <Alert type="error" showIcon message="上传处理记录加载失败"
      description="暂时无法确认材料处理状态，请刷新后查看，勿据此重复上传。"
      action={<Button size="small" onClick={onRefresh}>重新加载处理记录</Button>} style={{ marginBottom: 12 }} />}
    <Table<ParseRunSummary> size="small" rowKey="id" loading={loading} dataSource={runs}
      pagination={{ defaultPageSize: 5, hideOnSinglePage: true }}
      locale={{ emptyText: failed ? '处理记录暂不可用' : '正在获取处理记录…' }}
      columns={[
        { title: '上传材料', render: (_, run) => run.filenames.filter(Boolean).join('、') || '已提交材料' },
        { title: '处理状态', render: (_, run) => <Space direction="vertical" size={4}>
          <Tag color={run.state === 'failed' || run.state === 'interrupted' || run.task_state === 'failed'
            || run.task_state === 'interrupted' ? 'warning' : 'processing'}>{status(run)}</Tag>
          {run.detail && <span>{run.detail}</span>}
        </Space> },
        { title: '操作', render: (_, run) => run.task_code
          ? <Button type="link" onClick={() => onOpen(run.task_code!)}>查看任务</Button>
          : isOperator && run.state === 'completed' && !['queued', 'running'].includes(run.task_state ?? '')
            ? <Space>
              <Button size="small" loading={resuming === run.id} disabled={!!resuming}
                onClick={() => onContinue(run.id)}>继续保存</Button>
              {!run.create_task && <Button type="link" onClick={() => onInspect(run.id)}>查看识别结果</Button>}
            </Space>
            : <span className="muted">{run.state === 'interrupted' || run.state === 'failed'
              ? '请经办人查看具体原因后处理' : '后台正在处理，无需重复提交'}</span> },
      ]} />
  </Card>
}
