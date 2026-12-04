import type {ReviewAssistConfig} from './model.js';

/** Error codes with which `fence` stops a job because the case revision or the analysed sources moved on before the
 * job could store or complete. Such a job is not a result for the current check: the page asks for the check again
 * under the current revision, once per revision, and a new job replaces the fenced one. */
export const FENCED_ANALYSIS_CODES=['stale_revision','analysis_source_stale'] as const;
export function fencedAnalysis(job:{state:string;error_code:string|null}):boolean{
  return job.state==='failed'&&(FENCED_ANALYSIS_CODES as readonly string[]).includes(job.error_code??'');
}
/** SQL condition excluding fenced jobs; `alias` is the jobs table alias. */
export const unfencedAnalysis=(alias:string)=>`NOT (${alias}.state='failed' AND ${alias}.error_code IN (${FENCED_ANALYSIS_CODES.map(code=>`'${code}'`).join(',')}))`;

/** How many AI cross-file checks one page may keep in flight. It follows the private model queue's slots
 * (`P1_QWEN_CONCURRENCY`, 1–3, read by the API and the Worker alike) and never exceeds 3, below the case's limit of
 * four pending or running analysis jobs. Without the model it is 1, as before. */
export function analysisConcurrency(config:Pick<ReviewAssistConfig,'service'>|undefined):number{
  const slots=config?.service.privateSlots??1;
  return Number.isInteger(slots)?Math.min(3,Math.max(1,slots)):1;
}
