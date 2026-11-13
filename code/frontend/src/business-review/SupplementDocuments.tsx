import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, App, Button, Collapse, Select, Space, Typography, Upload, type UploadFile } from 'antd'
import { InboxOutlined } from '@ant-design/icons'
import { api, apiErrorMessage } from '@/api'
import type { DocumentOut, FieldSource, ParseResult, ParsedField, SupplementDocumentInput } from '@/types'
import { FieldEvidenceEditor } from '@/parsing/FieldEvidenceEditor'
import { fieldReview } from '@/parsing/fieldReview'
import { DocumentTypeChoices, typeSelectionsValid, typeSelectionPayload, type TypeSelections } from '@/parsing/DocumentTypeChoices'
import { ClassificationAudit } from '@/parsing/DocumentClassificationHistory'

export default function SupplementDocuments({ code, existing, disabled, onChange, onBusy, onSource, autoParse = false, replacementTarget }: {
  code: string
  existing: DocumentOut[]
  disabled: boolean
  onChange: (docs: SupplementDocumentInput[]) => void
  onBusy: (busy: boolean) => void
  onSource: (source: FieldSource) => void
  autoParse?: boolean
  replacementTarget?: DocumentOut | null
}) {
  const { message } = App.useApp()
  const [files, setFiles] = useState<UploadFile[]>([])
  const [typeSelections, setTypeSelections] = useState<TypeSelections>(new Map())
  const [parsed, setParsed] = useState<ParseResult | null>(null)
  const [machineParsed, setMachineParsed] = useState<ParseResult | null>(null)
  const [replacements, setReplacements] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState('')
  const [runId, setRunId] = useState('')
  const [error, setError] = useState('')
  const [invalidFields, setInvalidFields] = useState<Set<string>>(new Set())
  const generation = useRef(0)
  const inFlight = useRef(false)
  const realFiles=useMemo(() => files.map(f => f.originFileObj).filter((f): f is NonNullable<typeof f> => !!f), [files])
  const changeTypes=useCallback((choices: TypeSelections) => {
    generation.current++; setTypeSelections(choices); setParsed(null); setInvalidFields(new Set()); setReplacements({}); setProgress(''); setRunId(''); setError('')
  }, [])
  const notify = useRef(onChange); notify.current = onChange
  useEffect(() => {
    generation.current++; inFlight.current = false; setFiles([]); setTypeSelections(new Map()); setParsed(null); setMachineParsed(null); setInvalidFields(new Set()); setReplacements({}); setBusy(false); setProgress(''); setRunId(''); setError('')
    return () => { generation.current++ }
  }, [code])
  useEffect(() => {
    notify.current(parsed?.documents.map((d, di) => ({
      doc_code: d.doc_code, type_code: d.type_code, pdf_file: d.pdf_file,
      parse_run_id: parsed.parse_run_id, replaces_doc_code: replacements[d.doc_code] || null,
      fields: Object.fromEntries(d.fields.map(f => [f.key, f.value])),
      field_confirmations: Object.fromEntries(d.fields.filter((f, fi) =>
        fieldReview(f, machineParsed?.documents[di]?.fields[fi]).edited || f.confirmation_reason?.trim())
        .map(f => [f.key, f.confirmation_reason?.trim() ?? ''])),
      field_sources: Object.fromEntries(d.fields.filter(f => f.source).map(f => [f.key, f.source!])),
    })) ?? [])
  }, [parsed, replacements, machineParsed])
  useEffect(() => { onBusy(busy || files.length > 0 && !parsed || invalidFields.size > 0) }, [busy, files.length, parsed, invalidFields, onBusy])
  const parse = async () => {
    if (!typeSelectionsValid(typeSelections)) return
    const current = generation.current
    if (!realFiles.length || inFlight.current) return
    inFlight.current = true
    setBusy(true); setParsed(null); setMachineParsed(null); setInvalidFields(new Set()); setError('')
    try {
      const result = await api.parseFiles(realFiles, text => { if (current === generation.current) setProgress(text) }, id => { if (current === generation.current) setRunId(id) }, typeSelectionPayload(realFiles, typeSelections))
      if (current !== generation.current) return
      if (!result.parse_run_id || !result.documents.length || result.documents.some(d => d.type_code === 'UNKNOWN')) {
        setError('存在尚未完成识别的文件，请核实文件类别并重新识别。'); return
      }
      setParsed(result); setMachineParsed(result)
      setReplacements(replacementTarget && result.documents[0]?.type_code === replacementTarget.type_code
        ? { [result.documents[0].doc_code]: replacementTarget.doc_code } : {})
      message.success('材料识别完成，可选查改或替换；保存后由你发起重审')
    } catch (error) { if (current === generation.current) setError(apiErrorMessage(error, '文件识别未完成；本次补件尚未提交。')) }
    finally { if (current === generation.current) { inFlight.current = false; setBusy(false) } }
  }
  useEffect(() => {
    if (!autoParse || disabled || !realFiles.length || parsed || busy || error || !typeSelectionsValid(typeSelections)) return
    const timer = window.setTimeout(() => { void parse() }, 0)
    return () => window.clearTimeout(timer)
    // Selection changes invalidate the receipt; field edits and replacement choices do not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoParse, disabled, realFiles, typeSelections, parsed, busy, error])
  const changeField = (doc: number, index: number, change: Partial<ParsedField>) => {
    setParsed(previous => previous && ({ ...previous, documents: previous.documents.map((d, di) => di !== doc ? d : ({
      ...d, fields: d.fields.map((f, fi) => fi === index ? { ...f, ...change } : f),
    })) }))
  }
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Upload.Dragger multiple={!replacementTarget} maxCount={replacementTarget ? 1 : undefined} accept=".pdf,.png,.jpg,.jpeg,.webp" beforeUpload={() => false} fileList={files} disabled={disabled || busy}
      onChange={info => { generation.current++; setFiles(info.fileList); setParsed(null); setInvalidFields(new Set()); setReplacements({}); setProgress(''); setRunId(''); setError('')
        const next = info.fileList.map(f => f.originFileObj)
        setTypeSelections(previous => new Map([...previous].filter(([file]) => next.includes(file as NonNullable<typeof next[number]>))))
      }}>
      <p className="ant-upload-drag-icon"><InboxOutlined /></p>
      <p className="ant-upload-text">点击或拖拽上传补件材料</p>
      <p className="ant-upload-hint">支持 PDF 和图片；识别后可查改，保存后由你选择何时重审。</p>
    </Upload.Dragger>
    {!!files.length && <DocumentTypeChoices files={realFiles}
      choices={typeSelections} disabled={disabled || busy} onChange={changeTypes} />}
    <Space wrap>
      {(!autoParse || error) && <Button onClick={() => void parse()} loading={busy}
        disabled={disabled || !files.length || !typeSelectionsValid(typeSelections)}>识别补充文件</Button>}
    </Space>
    {busy && <Alert type="info" showIcon message={progress || '正在读取实际文件'}
      description={runId ? `解析任务编号：${runId}` : undefined} />}
    {parsed && <Alert type="success" showIcon message={`识别完成，共 ${parsed.documents.length} 份补件单据，尚未保存`}
      description={parsed.documents.map(document => `${document.source_filename}：${replacements[document.doc_code]
        ? `替换 ${replacements[document.doc_code]}` : '新增材料'}`).join('；')} />}
    {error && <Alert type="error" message="补件文件识别未完成，本次补件尚未提交" description={error} showIcon />}
    {invalidFields.size > 0 && <Alert type="warning" showIcon message="有未完成的结构化编辑，请修正或放弃该编辑后提交；原值已保留。" />}
    <Typography.Text type="secondary">{replacementTarget ? `正在替换 ${replacementTarget.doc_code}；识别类别相同时预选替换，类别不同时请检查下方选择。` : '默认追加材料；需要时展开下方识别结果，可查改或选择替换旧件。'}保存材料不会自动启动业务审核。</Typography.Text>
    {parsed && <Collapse key={parsed.parse_run_id} items={parsed.documents.map((d, di) => ({
      key: d.doc_code, label: `${d.source_filename} · ${d.type_label}`,
      children: <Space direction="vertical" style={{ width: '100%' }}>
        <ClassificationAudit classification={d.classification} />
        <Select aria-label={`${d.source_filename}补件方式`} value={replacements[d.doc_code] || ''} style={{ width: '100%' }} disabled={disabled}
          onChange={value => setReplacements(previous => ({ ...previous, [d.doc_code]: value }))}
          options={[{ value: '', label: '作为新增支持材料' }, ...existing.filter(old => old.type_code === d.type_code).map(old => ({ value: old.doc_code, label: `替换 ${old.doc_code}` }))]} />
        <Button onClick={() => onSource({ doc_code: d.doc_code, pdf_file: d.pdf_file, page: 1, bbox: [] })}>查看补充原件</Button>
        {d.fields.map((field, fi) => <div key={field.key} style={{ width: '100%' }}>
          <Typography.Text strong>{field.label}</Typography.Text>
          <fieldset disabled={disabled} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
            <FieldEvidenceEditor field={field} onChange={value => changeField(di, fi, { value })}
              onValidityChange={valid => setInvalidFields(previous => {
                const next = new Set(previous); const key = `${di}:${fi}`
                if (valid) next.delete(key); else next.add(key)
                return next
              })}
              machineField={machineParsed?.documents[di]?.fields[fi]}
              onConfirm={reason => changeField(di, fi, { confirmation_reason: reason })}
              onLocate={source => onSource({ ...source, doc_code: d.doc_code, pdf_file: d.pdf_file })} />
          </fieldset>
          {field.source && <Button size="small" onClick={() => onSource({ ...field.source!, doc_code: d.doc_code, pdf_file: d.pdf_file })}>定位此字段</Button>}
        </div>)}
      </Space>,
    }))} />}
  </Space>
}
