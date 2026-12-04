import type {CrossFileCheck} from '@hsbc/contracts/review-checklist';
import {nextSemanticAction} from './cross-file-semantic-queue.ts';

export type SemanticTask={check:CrossFileCheck;fieldId:string};
export type SemanticRun={task:SemanticTask;action:'start'|'retry'|'rerun'};
/** A job the server accepted, kept until the checklist shows it or a checklist read after it does not. */
export interface SemanticLaunch {jobId:string;at:number}

/** The page never keeps more than three checks in flight, below the server's limit of four per case. */
export const MAX_SEMANTIC_SLOTS=3;
/** The server's hint (`AnalysisState.concurrency`, following the private model queue). Older servers send none, so
 * checks then run one at a time as before. */
export function semanticSlots(hint:number|undefined):number{
  return typeof hint==='number'&&Number.isInteger(hint)?Math.min(MAX_SEMANTIC_SLOTS,Math.max(1,hint)):1;
}

/** Checks holding a slot, each counted once: requests on their way, accepted jobs the checklist does not show yet,
 * and jobs the checklist shows as pending. An accepted job stops counting on its own once a checklist read that
 * started after it still does not show it, so a lost or reused job id cannot hold a slot for good. */
export function occupiedSemanticSlots({checks,posting,launched,rowsUpdatedAt}:{checks:readonly CrossFileCheck[];posting:Iterable<string>;launched:ReadonlyMap<string,SemanticLaunch>;rowsUpdatedAt:number}):Set<string>{
  const ids=new Set(posting);
  for(const check of checks)if(check.semantic?.state==='pending')ids.add(check.id);
  for(const [id,launch] of launched){
    const check=checks.find(c=>c.id===id);
    if(!check||check.semantic?.jobId===launch.jobId)continue;
    if(launch.at>=rowsUpdatedAt)ids.add(id);
  }
  return ids;
}
/** Launch records that no longer need tracking: the check left the scope, the checklist shows the job, or a later
 * checklist read did not. */
export function settledLaunches(checks:readonly CrossFileCheck[],launched:ReadonlyMap<string,SemanticLaunch>,rowsUpdatedAt:number):string[]{
  return [...launched].filter(([id,launch])=>{const check=checks.find(c=>c.id===id);return !check||check.semantic?.jobId===launch.jobId||launch.at<rowsUpdatedAt;}).map(([id])=>id);
}

/** What to start now. First runs and server-authorized retries fill the free slots first; checks the reviewer asked
 * to check again wait until no first run remains, as before. A check already holding a slot or already attempted
 * under the same key is never sent twice. */
export function plannedSemanticRuns({tasks,reruns,occupied,slots,attempted,key,rerunKey}:{
  tasks:readonly SemanticTask[];reruns:readonly SemanticTask[];occupied:ReadonlySet<string>;slots:number;attempted:ReadonlySet<string>;
  key:(check:CrossFileCheck)=>string;rerunKey:(check:CrossFileCheck)=>string;
}):SemanticRun[]{
  const free=slots-occupied.size;
  const first=tasks.filter(({check})=>nextSemanticAction(check)&&!occupied.has(check.id)&&!attempted.has(key(check)));
  if(first.length)return free>0?first.slice(0,free).map(task=>({task,action:nextSemanticAction(task.check)!})):[];
  if(free<=0)return [];
  return reruns.filter(({check})=>!occupied.has(check.id)&&!attempted.has(rerunKey(check))).slice(0,free).map(task=>({task,action:'rerun' as const}));
}
