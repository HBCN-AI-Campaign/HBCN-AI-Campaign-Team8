import type { BusinessReviewRun, CheckResult, DocumentOut, FieldSource, TaskDetail } from '@/types'
import { typeLabel } from '@/utils'
import PaymentReviewSummary from './PaymentReviewSummary'
import './TaskBusinessOverview.css'

export interface TaskBusinessOverviewProps {
  detail: TaskDetail | null
  selectedDocumentId: number | null
  selectedField: { docId: number; fieldKey: string; label: string } | null
  review: BusinessReviewRun | null
  checks: CheckResult[]
  loading?: boolean
  onSelectField: (document: DocumentOut, fieldKey: string, label: string) => void
  onSelectDocument: (document: DocumentOut) => void
  onViewDocument: (docId: number) => void
  onLocateEvidence?: (source: FieldSource) => void
  onSelectFinding?: (findingId: string) => void
  onSelectFindings?: (findingIds: string[]) => void
  paymentMaterialIds?: Map<number, number[]>
  onRefresh?: () => void
  refreshing?: boolean
  onExport?: () => void
  exporting?: boolean
  exportDisabled?: boolean
  retrySlotId?: string
}

export default function TaskBusinessOverview({ detail, selectedDocumentId, review, checks, loading,
  onSelectDocument, onViewDocument, onLocateEvidence, onSelectFinding, onSelectFindings,
  paymentMaterialIds, onRefresh, refreshing, onExport, exporting, exportDisabled, retrySlotId }: TaskBusinessOverviewProps) {
  const selected = detail?.documents.find(doc => doc.id === selectedDocumentId)
  return <section className="tbo" aria-label="业务概览" aria-busy={loading}>
    <header className="tbo-heading"><strong>概览</strong>{selected && <span>{`${typeLabel(selected.type_code)} · ${selected.doc_code}`}</span>}
      {selected && <button type="button" className="tbo-original" disabled={!selected.pdf_file} onClick={() => onViewDocument(selected.id)}>{selected.pdf_file ? '查看原件' : '无原件'}</button>}
    </header>
    <div className="tbo-body">
      <PaymentReviewSummary taskCode={detail?.task_code} documents={detail?.documents ?? []} review={review} checks={checks}
        selectedDocumentId={selectedDocumentId} onViewDocument={onViewDocument} onSelectDocument={onSelectDocument}
        onLocateEvidence={onLocateEvidence} onSelectFinding={onSelectFinding} onSelectFindings={onSelectFindings}
        paymentMaterialIds={paymentMaterialIds} onRefresh={onRefresh} refreshing={refreshing}
        onExport={onExport} exporting={exporting} exportDisabled={exportDisabled} retrySlotId={retrySlotId} />
    </div>
  </section>
}
