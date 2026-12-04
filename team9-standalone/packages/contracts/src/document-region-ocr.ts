import { z } from 'zod';
import { DocumentRegionSchema } from './evidence.js';
/** v2 also re-reads text lines that only one OCR engine read, with up to six crops per page (two for source gaps, four for such text)
 * and sixteen per document. v3 keeps the six per page and scales the document budget with its length: six per page, at most 40, each
 * page holding at most its share of what the document has left. Stored v1/v2 receipts and page summaries stay readable; new requests
 * are always v3. */
export const REGION_OCR_VERSION = 'bounded-region-ocr-v3' as const;
export const REGION_OCR_V1 = 'bounded-region-ocr-v1' as const;
export const REGION_OCR_V2 = 'bounded-region-ocr-v2' as const;
const storedVersion = z.enum([REGION_OCR_V1, REGION_OCR_V2, REGION_OCR_VERSION]);
const id = z.string().min(1).max(200), hash = z.string().regex(/^[a-f0-9]{64}$/);
const box = z.tuple([z.number().finite(), z.number().finite(), z.number().finite(), z.number().finite()]);
export const DocumentRegionCropSchema = z.strictObject({
  schema_version: z.literal('p0.v1'), crop_id: id, occurrence_id: id, page_asset_id: id,
  document_version_id: id, parse_revision: id, page_image_sha256: hash, image_sha256: hash,
  requested_box: box, crop_box: box, context_pixels: z.number().int().min(0).max(512),
  width: z.number().int().positive(), height: z.number().int().positive(),
  resize: z.strictObject({ x: z.number().positive(), y: z.number().positive() }),
  local_to_page: z.tuple([z.number().finite(), z.number().finite(), z.number().finite(), z.number().finite(), z.number().finite(), z.number().finite()]),
});
export const DocumentRegionOcrRequestSchema = z.strictObject({
  version: z.literal(REGION_OCR_VERSION), sourcePageHash: hash, sourceArtifactHash: hash, crop: DocumentRegionCropSchema,
  sourceRegionIds: z.array(id).min(1).max(16),
  reasons: z.array(z.enum(['source_conflict', 'empty_region', 'low_resolution_region', 'single_channel_text'])).min(1).max(4),
});
export const DocumentRegionOcrReceiptSchema = z.strictObject({
  version: storedVersion, requestHash: hash, crop: DocumentRegionCropSchema,
  status: z.enum(['ready', 'partial', 'failed']), regions: z.array(DocumentRegionSchema).max(2000),
  coverageGaps: z.array(id).max(100),
  configurationVersions: z.strictObject({ layout: hash.nullable(), localization: hash.nullable() }),
});
export const DocumentRegionOcrSummarySchema = z.strictObject({
  version: storedVersion, status: z.enum(['not_needed', 'ready', 'partial']),
  planned: z.number().int().min(0).max(6),
  results: z.array(z.strictObject({
    cropId: id, requestHash: hash, receiptHash: hash.nullable(),
    state: z.enum(['ready', 'partial', 'failed', 'unknown', 'budget_exhausted', 'disabled']),
    sourceRegionIds: z.array(id).min(1).max(16), addedRegionIds: z.array(id).max(2000),
  })).max(6),
  coverageGaps: z.array(id).max(100),
});
export type DocumentRegionOcrRequest = z.infer<typeof DocumentRegionOcrRequestSchema>;
export type DocumentRegionOcrReceipt = z.infer<typeof DocumentRegionOcrReceiptSchema>;
export type DocumentRegionOcrSummary = z.infer<typeof DocumentRegionOcrSummarySchema>;
