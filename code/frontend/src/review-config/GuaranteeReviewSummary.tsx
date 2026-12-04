import type { BusinessReviewFinding, BusinessReviewRun, DocumentOut } from '@/types'
import PaymentReviewSummary, { type SummaryDocumentType } from '@/views/task-object/PaymentReviewSummary'

/** Guarantee uses the same mature summary renderer; only object grouping differs. */
export default function GuaranteeReviewSummary({ review, selectedId, documents, documentTypes, onFinding, onFindings, onDetails }: {
  review: BusinessReviewRun | null; selectedId: number | null; documents: DocumentOut[]
  documentTypes?: SummaryDocumentType[]
  onFinding: (finding: BusinessReviewFinding) => void; onFindings?: (ids: string[]) => void; onDetails: () => void
}) {
  return <section aria-label="担保审核概览">
    <PaymentReviewSummary taskCode={review?.task_code} documents={documents} review={review}
      selectedDocumentId={selectedId} summaryBusinessKind="guarantee" documentTypes={documentTypes}
      onSelectFindings={ids => {
        if (!ids.length) { onDetails(); return }
        if (onFindings) { onFindings(ids); return }
        const finding = review?.findings.find(item => item.finding_id === ids[0])
        if (finding) onFinding(finding)
      }} />
  </section>
}
