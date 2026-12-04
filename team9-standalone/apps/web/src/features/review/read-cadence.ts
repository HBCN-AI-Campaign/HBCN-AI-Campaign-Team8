import type {ReviewRoundsState} from '@hsbc/contracts/review-rounds';

/** Rounds are re-read every 5 s while the system is running a round's review (and until the first answer), so its
 * completion still refreshes the review at once. Otherwise they follow the review state's 30 s pace: the person's own
 * round commands refresh them immediately, and changes made by other people are human-paced. */
export function roundsRefetchInterval(state:ReviewRoundsState|undefined):number{
  return !state||state.items.some(round=>round.status==='pending'||round.status==='running')?5000:30_000;
}

/** A large read is re-read no more often than four times its own read time, and at least every 15 s. */
export function readRefetchInterval(lastReadMs:number|undefined):number{return Math.max(15_000,(lastReadMs??0)*4);}
/** A large checklist follows the same pace. */
export function checklistRefetchInterval(lastReadMs:number|undefined):number{return readRefetchInterval(lastReadMs);}

/** Remembers the latest value per key and reports whether it replaced a different, earlier value. Hooks mounted in
 * several places share one record, so a change is acted on once, and mounting with a known value is not a change. */
export function changeTracker(){
  const seen=new Map<string,string>();
  return (key:string,value:string):boolean=>{const previous=seen.get(key);seen.set(key,value);return previous!==undefined&&previous!==value;};
}
