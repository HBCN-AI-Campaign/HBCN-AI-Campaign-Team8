import { Alert, Collapse } from 'antd'
import type { FieldResolutionSummary } from './fieldResolution'

export default function FieldResolutionNotice({ summary }: { summary: FieldResolutionSummary }) {
  return <Alert
    type={summary.outcome === 'success' ? 'success' : summary.outcome === 'partial_failure' ? 'warning' : 'error'}
    showIcon message={summary.message}
    description={<>
      <div>执行轨迹：{summary.traceCount} 条；技术错误：{summary.errorCount} 条（同一字段可能对应多条错误）。</div>
      {!!summary.diagnostics.length && <Collapse size="small" items={[{
        key: 'failures', label: '未完成处理的字段 / 单据及技术原因',
        children: <ul>{summary.diagnostics.map((line, index) => <li key={index}>{line}</li>)}</ul>,
      }]} />}
    </>} />
}
