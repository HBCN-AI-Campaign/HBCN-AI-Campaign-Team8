/** C1 contract adapter. Kept separate from the currently mounted legacy review API. */
import { api, http } from '@/api'
import type { BusinessReview, ReviewAudit, ReviewDisposition, FieldCorrection, GoodsReviewContext, GoodsReviewInput, ReviewRetry } from './types'
const path = (code: string) => `/api/tasks/${encodeURIComponent(code)}/business-review`
export const businessReviewApi = {
  ...api,
  async businessReview(code: string): Promise<BusinessReview> { return (await http.get<BusinessReview>(path(code))).data },
  async runBusinessReview(code: string): Promise<BusinessReview> { return (await http.post<BusinessReview>(`${path(code)}/run`, {}, { timeout: 300000 })).data },
  async retryBusinessReview(code: string, input: ReviewRetry): Promise<BusinessReview> { return (await http.post<BusinessReview>(`${path(code)}/retry`, input, { timeout: 300000 })).data },
  async recoverBusinessReview(code: string, input: ReviewRetry): Promise<BusinessReview> { return (await http.post<BusinessReview>(`${path(code)}/recover`, input, { timeout: 300000 })).data },
  async disposeBusinessReview(code: string, input: ReviewDisposition): Promise<BusinessReview> { return (await http.post<BusinessReview>(`${path(code)}/dispose`, input)).data },
  async correctBusinessField(code: string, input: FieldCorrection): Promise<unknown> { return (await http.post(`${path(code)}/correct`, input)).data },
  async reviewTradeTermsScope(code: string, input: { input_digest: string; doc_code: string; all_pages_checked: boolean; references: string; clauses: string; page: number; quote: string; reason: string }): Promise<unknown> { return (await http.post(`${path(code)}/terms-scope`, input)).data },
  async businessReviewAudit(code: string): Promise<ReviewAudit[]> { return (await http.get<ReviewAudit[]>(`${path(code)}/audit`)).data },
  async goodsReviewContext(code: string): Promise<GoodsReviewContext> { return (await http.get<GoodsReviewContext>(`${path(code)}/goods`)).data },
  async reviewGoods(code: string, input: GoodsReviewInput): Promise<unknown> { return (await http.post(`${path(code)}/goods`, input)).data },
}
