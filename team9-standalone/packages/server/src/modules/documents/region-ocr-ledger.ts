import { randomUUID } from 'node:crypto';
import { setTimeout as wait } from 'node:timers/promises';
import type { Pool, PoolClient } from 'pg';
import { DocumentRegionOcrRequestSchema, DocumentRegionOcrReceiptSchema, type DocumentRegionOcrRequest,
  type DocumentRegionOcrReceipt } from '@hsbc/contracts/document-region-ocr';
import { configHash } from '../review/opa.js';
import { transaction } from '../../infrastructure/database/client.js';
import { sha256 } from '../../document/evidence.js';
import { combineOcrRegion, validateCrop } from '../../document/regions.js';
import { PageAssetSchema, type PageAsset } from '@hsbc/contracts/evidence';
import type { DocumentOcrAdapter } from './engine/page.js';
import { ServiceError } from '../../infrastructure/integrations/http.js';
export interface RegionOcrDispatchResult {
  state: 'ready' | 'partial' | 'failed' | 'unknown' | 'budget_exhausted' | 'disabled';
  receipt?: DocumentRegionOcrReceipt;
  receiptHash?: string;
  /** A narrower reason than `region_ocr_<state>`: the page's share of the document budget is used up, or OCR capacity stayed busy. */
  coverageGap?: 'region_ocr_page_share_exhausted' | 'region_ocr_capacity_busy';
}
/** `perPage` bounds every crop of a page; a document may use `perPage` for each of its pages, at most `perDocument` (v2 allowed
 * sixteen whatever its length). Within a page, source gaps (conflicts, empty or unclear layout regions) keep their own two crops
 * and text read by only one engine may use up to four more. Across pages a page holds at most its share of what the document has
 * left (`regionOcrPageShare`). `capacityWaitMs` bounds how long one page waits while every OCR process refuses work. */
export const REGION_OCR_LIMITS = { perPage: 6, perDocument: 40, sourceGapsPerPage: 2, singleChannelPerPage: 4, cropPixels: 2_000_000, imageBytes: 2 * 1024 * 1024,
  responseBytes: 4 * 1024 * 1024, pageAreaRatio: 0.2, capacityWaitMs: 60_000 } as const;
/** Crops one parse of a `totalPages` document may request in all: six per page up to 40 (one to six pages: 6–36). */
export function regionOcrDocumentBudget(totalPages: number): number {
  return Math.min(REGION_OCR_LIMITS.perDocument, REGION_OCR_LIMITS.perPage * Math.max(0, totalPages));
}
/** Crops page `pageNumber` may hold: an even share, rounded up, of the budget the other pages have not used, spread over
 * this page and the pages after it, never above the per-page limit. Pages are read in order, so a page that needs less
 * leaves the rest to later pages and the budget is not spent on the first pages alone. Only page positions and recorded
 * requests decide it; no field, value or model output does. */
export function regionOcrPageShare(totalPages: number, pageNumber: number, usedOnOtherPages: number): number {
  const left = regionOcrDocumentBudget(totalPages) - usedOnOtherPages, pages = totalPages - pageNumber + 1;
  return left > 0 && pages > 0 ? Math.min(REGION_OCR_LIMITS.perPage, Math.ceil(left / pages)) : 0;
}
/** Why one more crop may not be reserved for page `pageNumber`, given the requests the parse has already recorded. */
export function regionOcrBudgetRefusal(totalPages: number, pageNumber: number, recorded: { total: number; page: number }): RegionOcrDispatchResult | undefined {
  if (recorded.total >= regionOcrDocumentBudget(totalPages)) return { state: 'budget_exhausted' };
  if (recorded.page >= regionOcrPageShare(totalPages, pageNumber, recorded.total - recorded.page))
    return { state: 'budget_exhausted', coverageGap: 'region_ocr_page_share_exhausted' };
  return undefined;
}
/** HTTP 429/503 from the OCR service: every OCR process refused the crop before reading it. */
const capacityRefused = (error: unknown) => error instanceof ServiceError && error.code === 'ocr_busy' && error.retryable;
/** Private OCR has its own append-only receipts; it is not a cloud model call.
 * Fences surround dispatch and settlement. Unknown execution never repeats. */
export class DocumentRegionOcrLedger {
  private capacityWaitedMs = 0;
  private capacityBusy = false;
  constructor(private readonly pool: Pool, private readonly job: { id: string; document_version_id: string; total_pages: number },
    private readonly fence: (db: PoolClient) => Promise<void>, private readonly options: { capacityWaitMs?: number } = {}) {
    const budget = options.capacityWaitMs ?? REGION_OCR_LIMITS.capacityWaitMs;
    if (!Number.isInteger(budget) || budget < 0 || budget > REGION_OCR_LIMITS.capacityWaitMs) throw new Error('region_ocr_capacity_wait_invalid');
  }
  async execute(page: PageAsset, raw: DocumentRegionOcrRequest, image: Uint8Array,
    ocr: Pick<DocumentOcrAdapter, 'parse'> | undefined, signal?: AbortSignal): Promise<RegionOcrDispatchResult> {
    const request = DocumentRegionOcrRequestSchema.parse(raw), requestHash = configHash(request), crop = request.crop;
    PageAssetSchema.parse(page);
    validateCrop(page, crop);
    const bytes = Buffer.from(image), [left, top, right, bottom] = crop.requested_box;
    if (crop.parse_revision !== this.job.id || crop.document_version_id !== this.job.document_version_id ||
      page.document_version_id !== this.job.document_version_id || page.parse_revision !== this.job.id ||
      page.page_number > this.job.total_pages || page.page_asset_id !== crop.page_asset_id ||
      request.sourcePageHash !== crop.page_image_sha256 ||
      left < 0 || top < 0 || right > page.width || bottom > page.height || right <= left || bottom <= top ||
      (crop.crop_box[2] - crop.crop_box[0]) * (crop.crop_box[3] - crop.crop_box[1]) / (page.width * page.height) > REGION_OCR_LIMITS.pageAreaRatio ||
      crop.crop_box[0] > left || crop.crop_box[1] > top || crop.crop_box[2] < right || crop.crop_box[3] < bottom ||
      bytes.length < 24 || bytes.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a' ||
      bytes.readUInt32BE(16) !== crop.width || bytes.readUInt32BE(20) !== crop.height ||
      image.length > REGION_OCR_LIMITS.imageBytes || crop.width * crop.height > REGION_OCR_LIMITS.cropPixels ||
      sha256(image) !== crop.image_sha256) throw new Error('region_ocr_source_mismatch');
    signal?.throwIfAborted();
    const reserved = await transaction(this.pool, async db => {
      await this.fence(db);
      await db.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))', [`region-ocr:${this.job.id}`]);
      const old = (await db.query(`SELECT q.id,q.request_hash,q.body,r.body AS receipt,r.body_hash
        FROM business.document_region_ocr_requests q LEFT JOIN business.document_region_ocr_receipts r ON r.request_id=q.id
        WHERE q.job_id=$1 AND q.crop_id=$2`, [this.job.id, crop.crop_id])).rows[0];
      if (old) {
        if (old.request_hash !== requestHash || configHash(old.body) !== old.request_hash) return { state: 'unknown' as const };
        if (!old.receipt) return { state: 'unknown' as const };
        const receipt = DocumentRegionOcrReceiptSchema.parse(old.receipt);
        if (configHash(receipt) !== old.body_hash || receipt.requestHash !== requestHash ||
          configHash(receipt.crop) !== configHash(crop)) throw new Error('region_ocr_receipt_integrity_failed');
        return { state: receipt.status, receipt, receiptHash: old.body_hash as string };
      }
      if (!ocr) return { state: 'disabled' as const };
      // OCR stayed busy past this page's wait budget: later crops of the page are not reserved at all.
      if (this.capacityBusy) return { state: 'budget_exhausted' as const, coverageGap: 'region_ocr_capacity_busy' as const };
      const counts = (await db.query(`SELECT count(*)::int AS total,
        count(*) FILTER(WHERE q.page_number=$2)::int AS page,
        count(*) FILTER(WHERE r.request_id IS NULL)::int AS unknown
        FROM business.document_region_ocr_requests q LEFT JOIN business.document_region_ocr_receipts r ON r.request_id=q.id WHERE q.job_id=$1`,
      [this.job.id, page.page_number])).rows[0];
      if (counts.unknown) return { state: 'unknown' as const };
      const refused = regionOcrBudgetRefusal(this.job.total_pages, page.page_number, counts);
      if (refused) return refused;
      const id = randomUUID();
      await db.query(`INSERT INTO business.document_region_ocr_requests(id,job_id,page_number,crop_id,request_hash,body)
        VALUES($1,$2,$3,$4,$5,$6)`, [id, this.job.id, page.page_number, crop.crop_id, requestHash, JSON.stringify(request)]);
      return { id };
    });
    if (!('id' in reserved)) return reserved;
    // Only an explicit capacity refusal (nothing was read) sends the same reserved request again, after the service's
    // Retry-After and within this page's wait budget, one request at a time. A transport error, timeout or any other
    // failure has an unknown outcome and is never sent again.
    await transaction(this.pool, this.fence);
    signal?.throwIfAborted();
    let response: Awaited<ReturnType<DocumentOcrAdapter['parse']>> | undefined;
    // A band of text only one engine read is re-read as plain text: the layout model took the same area for a picture.
    const readAsText = request.reasons.includes('single_channel_text');
    const waitBudget = this.options.capacityWaitMs ?? REGION_OCR_LIMITS.capacityWaitMs;
    while (!response) {
      const started = performance.now();
      try { response = await ocr!.parse(image, { returnWordBox: true, ...(readAsText ? { layoutDetection: false as const } : {}), signal }); }
      catch (error) {
        signal?.throwIfAborted();
        if (!capacityRefused(error)) {
          await transaction(this.pool, this.fence);
          return { state: 'unknown' };
        }
        this.capacityWaitedMs += performance.now() - started;
        const remaining = waitBudget - this.capacityWaitedMs;
        if (remaining <= 0) { this.capacityBusy = true; break; }
        const delay = Math.min(remaining, Math.max(1, (error as ServiceError).retryAfterMs ?? 2000)), waitStarted = performance.now();
        await wait(delay, undefined, { signal });
        this.capacityWaitedMs += Math.max(delay, performance.now() - waitStarted);
        await transaction(this.pool, this.fence);
        signal?.throwIfAborted();
      }
    }
    signal?.throwIfAborted();
    let receipt: DocumentRegionOcrReceipt;
    // The crop was refused, never read: settle it as failed so the page's later crops are not blocked as unknown.
    if (!response) receipt = DocumentRegionOcrReceiptSchema.parse({ version: request.version, requestHash, crop, status: 'failed',
      regions: [], coverageGaps: ['region_ocr_capacity_busy'], configurationVersions: { layout: null, localization: null } });
    else try {
      if (Buffer.byteLength(JSON.stringify(response)) > REGION_OCR_LIMITS.responseBytes) throw new Error('region_ocr_response_budget');
      const combined = combineOcrRegion({ page, crop, response, targets: [] });
      receipt = DocumentRegionOcrReceiptSchema.parse({ version: request.version, requestHash, crop, status: combined.status,
        regions: combined.regions, coverageGaps: combined.coverage_gaps, configurationVersions: combined.configuration_versions });
    } catch {
      // The response completed, but did not establish usable mapped evidence.
      receipt = DocumentRegionOcrReceiptSchema.parse({ version: request.version, requestHash, crop, status: 'failed',
        regions: [], coverageGaps: ['region_ocr_response_unusable'], configurationVersions: { layout: null, localization: null } });
    }
    const receiptHash = configHash(receipt);
    await transaction(this.pool, async db => {
      await this.fence(db); signal?.throwIfAborted();
      await db.query(`INSERT INTO business.document_region_ocr_receipts(request_id,body_hash,body) VALUES($1,$2,$3)`,
        [reserved.id, receiptHash, JSON.stringify(receipt)]);
    });
    return { state: receipt.status, receipt, receiptHash };
  }
}
