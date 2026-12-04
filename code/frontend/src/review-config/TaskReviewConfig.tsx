import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Modal, Space } from 'antd'
import { SettingOutlined } from '@ant-design/icons'
import { apiErrorMessage } from '@/api'
import { reviewConfigApi } from './api'
import ReviewOptions from './ReviewOptions'
import type { ReviewConfig } from './types'

export default function TaskReviewConfig({ code, canEdit, onChanged }: {
  code: string; canEdit: boolean; onChanged?: (value: ReviewConfig) => void
}) {
  const [open, setOpen] = useState(false)
  const [config, setConfig] = useState<ReviewConfig | null>(null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState('')
  const [retry, setRetry] = useState(0)
  const generation = useRef(0)
  useEffect(() => {
    const current = ++generation.current
    setConfig(null); setError(''); setNotice(''); setSaving(false)
    void reviewConfigApi.get(code).then(value => {
      if (current === generation.current) setConfig(value)
    }).catch(error => { if (current === generation.current) setError(apiErrorMessage(error, '审核选项读取失败')) })
    return () => { generation.current += 1 }
  }, [code, retry])
  const save = async (patch: Partial<ReviewConfig>) => {
    if (!config || saving || !canEdit) return
    const current = generation.current
    setSaving(true); setError(''); setNotice('')
    try {
      const value = await reviewConfigApi.save(code, patch)
      if (current !== generation.current) return
      setConfig(value); onChanged?.(value); setNotice('选项已保存，既有审核结果保留；后续审核使用新选项。')
    } catch (error) { if (current === generation.current) setError(apiErrorMessage(error, '保存未完成，选项未更新')) }
    finally { if (current === generation.current) setSaving(false) }
  }
  return <><Button aria-label="审核设置" icon={<SettingOutlined />} onClick={() => setOpen(true)}>审核设置</Button>
    <Modal title="审核设置" open={open} footer={null} onCancel={() => setOpen(false)}>
      <Space direction="vertical">
    {config && <ReviewOptions value={config} onChange={patch => void save(patch)} disabled={!canEdit || saving} />}
    {!config && !error && <span>正在读取审核选项…</span>}
    {error && <Alert type="error" showIcon message={error} action={<Button onClick={() => setRetry(v => v + 1)}>重新读取</Button>} />}
    {notice && <Alert type="success" message={notice} />}
      </Space>
    </Modal></>
}
