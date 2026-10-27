import { useEffect, useState } from 'react'
import { Alert, Collapse, Drawer, Empty, Spin, Table, Tag } from 'antd'
import { businessReviewApi as api } from '@/business-review/api'
import type { ReviewAudit, ReviewFinding } from './types'

const labels = { pass: '通过', fail: '存在差异', pending: '待处理', not_applicable: '不适用' }

export default function ReviewHistory({ code, onClose }: { code: string; onClose: () => void }) {
  const [rows, setRows] = useState<ReviewAudit[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    api.businessReviewAudit(code).then(data => {
      if (active) setRows(data.filter(row => ['retry_started', 'recovery_requested'].includes(row.kind) && row.data.previous_report).reverse())
    }).catch(() => { if (active) setError('历史报告读取失败，请关闭后重试') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [code])
  return <Drawer open title="历史审核报告" width={900} onClose={onClose}>
    <Alert showIcon type="info" message="历史报告只供追溯；完成审核须以当前材料和最新结论为准。" style={{ marginBottom: 16 }} />
    {error ? <Alert type="error" message={error} /> : loading ? <Spin /> : !rows.length ? <Empty description="尚无已保留的历史报告" /> : <Collapse items={rows.map(row => ({
      key: row.id, label: `审核版本 ${row.data.previous_revision} · ${row.created_at} · 操作人 ${row.user_id}`,
      children: <>
        <p>操作原因：{row.reason}</p>
        <Table<ReviewFinding> rowKey="id" size="small" pagination={{ pageSize: 10 }} dataSource={row.data.previous_report!.findings} columns={[
          { title: '比对项', dataIndex: 'name' },
          { title: '历史结论', render: (_, finding) => <Tag>{labels[finding.status]}</Tag> },
          { title: '历史依据与缺口', dataIndex: 'reason' },
        ]} />
      </>,
    }))} />}
  </Drawer>
}
