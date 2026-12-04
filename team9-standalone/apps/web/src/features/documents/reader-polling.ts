import type {ProcessingStatus} from './types.ts';
import {documentProcessingActive} from './reader-processing-status.ts';

type Status=Pick<ProcessingStatus,'status'|'parseRevision'|'progress'|'presentation'>;
const settled=(status:string)=>['ready','partial','completed','succeeded','failed','canceled','stale'].includes(status);

/** Directory, fields and signatures of a parse exist once its processing status reports the artifact. While the
 * parse still runs without one, they would only answer 409 `index_not_ready`, so the reader does not request them;
 * a parse that has stopped is asked once, so a failure still shows. Historical records and older servers that send
 * no presentation are read as before. */
export function readerArtifactReady(status:Pick<ProcessingStatus,'status'|'presentation'>|undefined,historical:boolean):boolean{
  if(historical)return true;
  if(!status)return false;
  if(!status.presentation)return true;
  return status.presentation.hasFieldArtifact||!documentProcessingActive(status);
}

/** The reader's header and panels follow one processing status. A change of the parse, its artifact or its
 * extraction re-reads the panels, a change of page progress re-reads the page list, and a change that leaves the
 * file settled also refreshes the case's check rows. The first status after opening changes nothing: every panel
 * reads for itself when it mounts or becomes ready. */
export function readerRefresh(previous:Status|undefined,next:Status):{panels:boolean;pages:boolean;review:boolean}{
  if(!previous)return {panels:false,pages:false,review:false};
  const artifact=(s:Status)=>JSON.stringify([s.parseRevision??null,s.status,s.presentation?.hasFieldArtifact??null,s.presentation?.extraction?.status??null,s.presentation?.sourceOnly??null]);
  const pages=(s:Status)=>JSON.stringify([s.parseRevision??null,s.status,s.progress?.completedPages??null,s.progress?.totalPages??null,s.presentation?.preview?.status??null,s.presentation?.preview?.pageCount??null]);
  const artifactChanged=artifact(previous)!==artifact(next);
  // A panel that only now becomes ready is enabled and reads by itself; refreshing it as well would read it twice.
  const panels=artifactChanged&&readerArtifactReady(previous,false)&&readerArtifactReady(next,false);
  const review=artifactChanged&&settled(next.status)&&!documentProcessingActive(next);
  return {panels,pages:pages(previous)!==pages(next)||panels,review};
}

/** What makes the status worth reading sooner again. */
export const processingChangeSignature=(status:Status|undefined)=>status?JSON.stringify([status.parseRevision??null,status.status,status.progress?.completedPages??null,status.progress?.totalPages??null,
  status.presentation?.hasFieldArtifact??null,status.presentation?.extraction?.status??null,status.presentation?.preview?.status??null]):'';

/** While the file is processed the status is read every 2 s at first, then less often while nothing changes (a
 * quarter of the time since the last change, at most every 10 s). An idle file keeps the 15 s check that notices a
 * parse started elsewhere. */
export function processingPollDelay(active:boolean,msSinceChange:number):number{
  if(!active)return 15_000;
  return Math.min(10_000,Math.max(2_000,Math.round(msSinceChange/4)));
}
