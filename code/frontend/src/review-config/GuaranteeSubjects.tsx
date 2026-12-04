import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Input, Drawer, Select, Space } from 'antd'
import type { DocumentOut } from '@/types'
import { apiErrorMessage } from '@/api'
import { reviewConfigApi } from './api'
import type { GuaranteeSubject, SubjectGroups } from './types'
import { randomId } from '@/utils'
import MaterialSidebar, { type MaterialTreeGroup } from '@/views/task-object/MaterialSidebar'

export default function GuaranteeSubjects({ code, documents, canEdit, onSelect, onOpenOriginal, onUpdated, canManageMaterials = false, onAddMaterial, onReplaceMaterial, onRemoveMaterial, selectedId = null, onSelectAll }: {
  code: string; documents: DocumentOut[]; canEdit: boolean
  selectedId?: number | null; onSelectAll?: () => void
  canManageMaterials?: boolean; onAddMaterial?: () => void
  onReplaceMaterial?: (doc: DocumentOut) => void; onRemoveMaterial?: (doc: DocumentOut) => void
  onSelect: (id: number) => void; onOpenOriginal: (id: number) => void; onUpdated: () => void
}) {
  const [groups, setGroups] = useState<SubjectGroups | null>(null)
  const [draft, setDraft] = useState<SubjectGroups>({ subjects: [], shared_document_ids: [] })
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [retry, setRetry] = useState(0)
  const [managedId, setManagedId] = useState<number | null>(null)
  const generation = useRef(0)
  const identity = JSON.stringify(documents.map(doc => [doc.id, doc.fields]))
  useEffect(() => {
    const request = ++generation.current
    setGroups(null); setError(''); setEditing(false); setSaving(false)
    void reviewConfigApi.subjects(code).then(data => { if (request === generation.current) setGroups(data) })
      .catch(error => { if (request === generation.current) setError(apiErrorMessage(error, '担保主体读取失败')) })
    return () => { generation.current += 1 }
  }, [code, identity, retry])
  const documentName = (doc: DocumentOut) => doc.fields?._parsing_current?.source_filename
    || doc.fields?._parsing?.source_filename
    || groups?.available_documents?.find(item => item.id === doc.id)?.label || doc.doc_code
  const options = documents.map(doc => ({ value: doc.id, label: documentName(doc) }))
  const update = (index: number, patch: Partial<GuaranteeSubject>) => setDraft(previous => ({ ...previous,
    subjects: previous.subjects.map((subject, i) => i === index ? { ...subject, ...patch } : subject) }))
  const save = async () => {
    if (draft.subjects.some(subject => !subject.name.trim())) { setError('请填写每位担保主体名称'); return }
    const request = generation.current
    setSaving(true); setError('')
    try {
      const saved = await reviewConfigApi.saveSubjects(code, draft)
      if (request !== generation.current) return
      setGroups(saved); setEditing(false); onUpdated()
    } catch (error) { if (request === generation.current) setError(apiErrorMessage(error, '关联保存未完成')) }
    finally { if (request === generation.current) setSaving(false) }
  }
  const assigned = new Set([...(groups?.shared_document_ids ?? []), ...(groups?.subjects ?? []).flatMap(subject => subject.document_ids)])
  const reminders = (Array.isArray(groups?.reminder) ? groups.reminder : [groups?.reminder])
    .filter((item): item is string => typeof item === 'string' && !!item.trim()).join('；')
  const treeGroups: MaterialTreeGroup[] = (groups?.subjects ?? []).map(subject => ({
    id: `subject-${subject.id}`, label: subject.name, documentIds: subject.document_ids,
  }))
  if (groups?.shared_document_ids.length) treeGroups.push({ id: 'shared', label: '共用材料', documentIds: groups.shared_document_ids })
  const unassignedIds = documents.filter(doc => !assigned.has(doc.id)).map(doc => doc.id)
  if (unassignedIds.length) treeGroups.push({ id: 'unassigned', label: '未分配材料', documentIds: unassignedIds })
  const associationLabel = groups?.source === 'operator' ? '人工已调整' : groups?.source === 'ai' || groups?.source === 'ai_suggested' ? 'AI关联建议' : '待核对关联建议'
  return <section className="guarantee-material-sidebar" aria-label="担保主体与材料">
    <MaterialSidebar documents={documents} nodes={[]} supports={[]} selectedId={selectedId} treeGroups={treeGroups}
      documentLabel={documentName} onSelect={doc => onSelect(doc.id)} onOpenOriginal={doc => onOpenOriginal(doc.id)} onSelectAll={onSelectAll}
      canManageMaterials={canEdit || canManageMaterials} onManageMaterials={() => {
        setDraft(structuredClone(groups ?? { subjects: [], shared_document_ids: [] })); setManagedId(documents[0]?.id ?? null); setEditing(true); setError('')
      }} navigationNotice={<>
        {error && <Alert type="error" showIcon message={error} action={!editing && <Button onClick={() => setRetry(v => v + 1)}>重试</Button>} />}
        {!groups && !error && <p className="mt-association-note">正在读取主体…</p>}
        {groups && <div className="mt-association-note">
          <span>{associationLabel}</span>
          {(reminders || groups.subjects.some(subject => subject.aliases?.some(alias => alias !== subject.name))) && <details>
            <summary>查看关联说明</summary>
            {reminders && <p>{reminders}</p>}
            {groups.subjects.filter(subject => subject.aliases?.some(alias => alias !== subject.name)).map(subject =>
              <p key={subject.id}>{subject.name} 别名：{subject.aliases!.filter(alias => alias !== subject.name).join(' / ')}</p>)}
          </details>}
        </div>}
      </>} />
    <Drawer open={editing} title="管理材料" onClose={() => !saving && setEditing(false)} width="min(760px, 94vw)"
      footer={canEdit && groups && <Button type="primary" loading={saving} onClick={() => void save()}>保存关联</Button>}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {error && <Alert type="error" showIcon message={error} />}
        <p>新增、替换或从本案移出材料；移出不删除历史原件。</p>
        {canManageMaterials && <Button type="primary" disabled={!onAddMaterial || saving} onClick={() => { setEditing(false); onAddMaterial?.() }}>新增材料</Button>}
        <Select aria-label="选择要管理的材料" style={{ width: '100%' }} options={options} value={managedId} onChange={setManagedId} />
        {documents.filter(doc => doc.id === managedId).map(doc => <Card key={doc.id} size="small" title={documentName(doc)}>
          <Space wrap>
            <Button onClick={() => onOpenOriginal(doc.id)}>看原文</Button>
            {canManageMaterials && <>
              <Button disabled={!onReplaceMaterial || saving} onClick={() => { setEditing(false); onReplaceMaterial?.(doc) }}>替换这份材料</Button>
              <Button danger disabled={!onRemoveMaterial || saving} onClick={() => onRemoveMaterial?.(doc)}>从本案移出</Button>
            </>}
          </Space>
        </Card>)}
        <h3 style={{ marginBottom: 0 }}>担保主体与材料关联</h3>
        <p>按担保人关联材料。授信函或共同保证书可共享；保存关联不代表材料内容已经核实。</p>
        {draft.subjects.map((subject, index) => <Card key={subject.id} size="small" extra={<Button disabled={saving || !canEdit || !groups} onClick={() => setDraft(value => ({ ...value, subjects: value.subjects.filter((_, i) => i !== index) }))}>移除主体</Button>}>
          <Space direction="vertical" style={{ width: '100%' }}>
            <Input aria-label={`主体${index + 1}名称`} value={subject.name} onChange={event => update(index, { name: event.target.value })} disabled={saving || !canEdit || !groups} />
            <Select aria-label={`主体${index + 1}类型`} value={subject.role} disabled={saving || !canEdit || !groups} onChange={role => update(index, { role })}
              options={[{ value: 'corporate_guarantee', label: '公司担保人' }, { value: 'personal_guarantee', label: '个人担保人' }]} />
            <Select aria-label={`主体${index + 1}材料`} mode="multiple" style={{ width: '100%' }} value={subject.document_ids} disabled={saving || !canEdit || !groups}
              onChange={document_ids => update(index, { document_ids })} options={options} />
          </Space>
        </Card>)}
        <Button disabled={saving || !canEdit || !groups} onClick={() => setDraft(value => ({ ...value, subjects: [...value.subjects,
          { id: `subject_${randomId()}`, name: '', role: 'personal_guarantee', document_ids: [] }] }))}>增加担保主体</Button>
        <label>共用材料</label><Select aria-label="共用担保材料" mode="multiple" style={{ width: '100%' }} value={draft.shared_document_ids}
          onChange={shared_document_ids => setDraft(value => ({ ...value, shared_document_ids }))} options={options} disabled={saving || !canEdit || !groups} />
      </Space>
    </Drawer>
  </section>
}
