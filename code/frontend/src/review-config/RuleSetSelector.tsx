import { useEffect, useState } from 'react'
import { Alert, Button, Select, Space } from 'antd'
import { apiErrorMessage } from '@/api'
import { reviewConfigApi } from './api'
import { isGuaranteeSet, type RuleSet } from './types'

export default function RuleSetSelector({ value, onChange, onLoaded, disabled = false, business }: {
  value: string; onChange: (id: string) => void; onLoaded?: (items: RuleSet[]) => void; disabled?: boolean; business?: 'guarantee'
}) {
  const [items, setItems] = useState<RuleSet[]>([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let current = true
    setLoading(true)
    void reviewConfigApi.ruleSets().then(data => {
      if (!current) return
      const available = data.items.filter(item => item.enabled && (!business || isGuaranteeSet(item.id)))
      setItems(available); onLoaded?.(available); setError('')
    }).catch(error => { if (current) setError(apiErrorMessage(error, '业务类别读取失败')) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [retry, business])
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Select aria-label="审核业务类别" value={items.some(item => item.id === value) ? value : undefined}
      placeholder="选择本次审核业务" loading={loading} disabled={disabled || loading || !!error}
      style={{ minWidth: 280 }} onChange={onChange}
      options={items.map(item => ({ value: item.id, label: item.name }))} />
    {error && <Alert type="error" showIcon message={error} action={<Button onClick={() => setRetry(value => value + 1)}>重试</Button>} />}
  </Space>
}
