import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Select, Space, message } from 'antd'
import { http } from '@/api'

interface Selection { model: string; models: { id: string; label: string }[] }
const endpoint = '/api/settings/review-model'

export default function ReviewModelSettings() {
  const [data, setData] = useState<Selection | null>(null)
  const [selected, setSelected] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const requestVersion = useRef(0)
  const load = async () => {
    const version = ++requestVersion.current
    setError('')
    try {
      const result = (await http.get<Selection>(endpoint)).data
      if (version !== requestVersion.current) return
      setData(result); setSelected(result.model)
    } catch {
      if (version === requestVersion.current) setError('审核模型加载失败，请重试。')
    }
  }
  useEffect(() => {
    void load()
    return () => { requestVersion.current++ }
  }, [])
  const save = async () => {
    const version = ++requestVersion.current
    setSaving(true); setError('')
    try {
      const result = (await http.put<Selection>(endpoint, { model: selected })).data
      if (version !== requestVersion.current) return
      setData(result)
      message.success('已保存。下次审核或单项重审将使用所选模型。')
    } catch {
      if (version !== requestVersion.current) return
      // The write may have committed before its response was lost. Read once; never repeat it automatically.
      try {
        const result = (await http.get<Selection>(endpoint)).data
        if (version !== requestVersion.current) return
        setData(result); setSelected(result.model)
        setError('保存响应未确认，已重新读取当前模型，请核对。')
      } catch {
        if (version === requestVersion.current) setError('保存响应未确认，当前模型读取失败，请重试读取。')
      }
    } finally {
      if (version === requestVersion.current) setSaving(false)
    }
  }
  return <section>
    <h2>审核模型</h2>
    <p>选择本站后续AI审核使用的模型，供经办人共用。已在执行的审核和历史结果保持原模型；OCR和原件图像识别不受影响。</p>
    {error && <Alert type="error" message={error} action={<Button disabled={saving} onClick={() => void load()}>重新读取</Button>} />}
    <Space wrap style={{ marginTop: 16 }}>
      <Select aria-label="审核模型" style={{ width: 280 }} value={selected || undefined}
        loading={!data && !error} disabled={!data || saving} onChange={setSelected}
        options={data?.models.map(item => ({ value: item.id, label: item.label }))} />
      <Button type="primary" loading={saving} disabled={!data || saving || selected === data.model}
        onClick={() => void save()}>保存模型选择</Button>
    </Space>
  </section>
}
