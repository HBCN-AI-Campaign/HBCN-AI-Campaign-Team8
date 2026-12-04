import {createHash} from 'node:crypto';
import {loadImage} from '@napi-rs/canvas';
import {z} from 'zod';
import type {OcrParseResult} from '../../document/ocr-client.js';
import type {DocumentOcrAdapter} from './engine/page.js';
import {ServiceError} from '../../infrastructure/integrations/http.js';

const hash = (value:Uint8Array|string)=>createHash('sha256').update(value).digest('hex');
const SourcePageSchema = z.object({
  hit:z.literal(true),schema:z.literal('light-source-page/1'),source_sha256:z.string().regex(/^[a-f0-9]{64}$/),
  source_version:z.string(),cache_sha256:z.string().regex(/^[a-f0-9]{64}$/),provider:z.enum(['textin','paddle','native_pdf']),
  page_count:z.number().int().positive(),original_images_verified:z.boolean(),
  image_sha256:z.string().regex(/^[a-f0-9]{64}$/),image_base64:z.string(),
  page:z.object({number:z.number().int().positive(),width:z.number().positive(),height:z.number().positive(),
    blocks:z.array(z.object({id:z.string(),text:z.string(),bbox:z.tuple([z.number(),z.number(),z.number(),z.number()]),
      source_geometry:z.unknown().optional(),method:z.string(),score:z.number().nullable()})).min(1)}),
}).passthrough();
export type ReusableSourcePage = z.infer<typeof SourcePageSchema>;

/** Map literal archived OCR into the existing layout DTO, never into fields.
 * The original response/geometry is archived separately by the caller. */
export function mapSourceLayout(source:ReusableSourcePage,width:number,height:number):OcrParseResult {
  if(Math.abs(width/height-source.page.width/source.page.height)>.005)throw new Error('source_render_aspect_mismatch');
  return {pages:[{markdown:source.page.blocks.map(block=>block.text).join('\n'),result:{
    width,height,model_settings:{use_doc_preprocessor:false,source_provider:source.provider,
      source_version:source.source_version,source_cache_sha256:source.cache_sha256},
    parsing_res_list:source.page.blocks.map((block,index)=>{
      const [l,t,r,b]=block.bbox;
      if(![l,t,r,b].every(Number.isFinite)||l<0||t<0||r>1||b>1||l>=r||t>=b)throw new Error('source_geometry_invalid');
      return {block_id:`${source.provider}:${block.id}`,block_order:index,block_label:'text',block_content:block.text,
        block_bbox:[l*width,t*height,r*width,b*height]};
    }),
  }}]};
}

/** The caller has already verified original ownership, immutable version and SHA. */
export async function reusableSource(original:Uint8Array,page:number,signal:AbortSignal,env:NodeJS.ProcessEnv=process.env) {
  const endpoint=env.LIGHT_SOURCE_REUSE_URL,token=env.LIGHT_SOURCE_REUSE_TOKEN;
  const required=env.LIGHT_SOURCE_REUSE_REQUIRED==='true';
  if(!endpoint||!token){if(required)throw new ServiceError('source_reuse_unconfigured');return undefined;}
  const url=new URL(endpoint);
  if(url.protocol!=='http:'||!['127.0.0.1','localhost'].includes(url.hostname)||url.username||url.password)throw new Error('source_reuse_requires_local_endpoint');
  url.searchParams.set('page',String(page));
  const response=await fetch(url,{method:'POST',body:new Uint8Array(original),headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/pdf'},signal:AbortSignal.any([signal,AbortSignal.timeout(60000)])});
  if(!response.ok){if(required)throw new ServiceError('source_reuse_unavailable');return undefined;}
  const payload=await response.json() as any;
  if(payload.hit===false){if(required)throw new ServiceError('source_reuse_missing');return undefined;}
  const source=SourcePageSchema.parse(payload);
  const native=source.provider==='native_pdf';
  if(source.source_sha256!==hash(original)||source.page.number!==page||source.source_version!==(native?'native-pdf-source/1':`normalized-ocr-pages/1:${source.provider}:source-v1`)
      ||hash(Buffer.from(source.image_base64,'base64'))!==source.image_sha256)throw new Error('source_reuse_integrity_failed');
  // The strict local verification run must never launch OCR/model fallback
  // when old caches lack the original provider receipt or fine geometry.
  if(required&&(payload.complete_source!==true||payload.geometry_level!=='source_geometry'
    ||(native?payload.source_integrity_verified!==true||payload.raw_receipts_status!=='not_applicable'
      :payload.original_images_verified!==true||payload.raw_receipts_available!==true)))throw new ServiceError('source_reuse_incomplete');
  let used=false;
  const ocr:DocumentOcrAdapter={parse:async image=>{
    const target=await loadImage(Buffer.from(image));
    const result=mapSourceLayout(source,target.width,target.height);used=true;return result;
  }};
  return {source,ocr,get used(){return used;}};
}
