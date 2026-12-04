import type {DraftAttachment} from '@hsbc/contracts/draft-attachment';

/** Whether an attachment can still change by itself: its upload is being checked, it is being read, or an assistant
 * turn is about to read it (`watched` holds the attachments the running turn reads). A ready, failed, rejected or
 * removed attachment only changes through the reviewer's own actions, which refresh the list themselves. */
export function attachmentSettling(item:Pick<DraftAttachment,'id'|'state'|'parseState'>,watched:ReadonlySet<string>):boolean{
  if(item.state==='issued'||item.state==='verifying'||item.parseState==='running')return true;
  return item.state==='registered'&&item.parseState==='idle'&&watched.has(item.id);
}
export const attachmentsSettling=(items:readonly Pick<DraftAttachment,'id'|'state'|'parseState'>[],watched:ReadonlySet<string>)=>items.some(item=>attachmentSettling(item,watched));

/** What a re-read can change; the next delay starts again from the shortest one when this changes. */
export const attachmentSignature=(items:readonly Pick<DraftAttachment,'id'|'state'|'parseState'>[])=>items.map(item=>`${item.id}:${item.state}:${item.parseState}`).join('|');

const DELAYS=[2000,3000,5000,8000] as const;
/** Back-off between re-reads while something is settling: 2 s, 3 s, 5 s, 8 s, then every 10 s, counted from the
 * last read that changed the list. */
export function attachmentPollDelay(unchangedReads:number):number{
  return DELAYS[Math.max(0,unchangedReads)]??10_000;
}
