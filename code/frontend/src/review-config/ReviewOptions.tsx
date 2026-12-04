import { Space, Switch, Typography } from 'antd'
import type { ReviewConfig } from './types'

export default function ReviewOptions({ value, onChange, disabled = false }: {
  value: Pick<ReviewConfig, 'assistant_fill_enabled' | 'privacy_enabled'>
  onChange: (value: Partial<ReviewConfig>) => void
  disabled?: boolean
}) {
  return <Space direction="vertical" size={8}>
    <Space><Switch aria-label="允许助手填写" checked={value.assistant_fill_enabled} disabled={disabled}
      onChange={assistant_fill_enabled => onChange({ assistant_fill_enabled })} />
      <Typography.Text>允许助手填写</Typography.Text>
      <Typography.Text type="secondary">按你的要求修改工作值，仍由人工核实；关闭后仍可分析和回答。</Typography.Text></Space>
    <Space><Switch aria-label="审核前脱敏" checked={value.privacy_enabled} disabled={disabled}
      onChange={privacy_enabled => onChange({ privacy_enabled })} />
      <Typography.Text>审核前脱敏</Typography.Text>
      <Typography.Text type="secondary">替换已识别的身份信息后审核，本地保留原件；未识别的自由文本仍需核对。</Typography.Text></Space>
  </Space>
}
