import { randomUUID } from 'node:crypto';
import { setTimeout as sleep } from 'node:timers/promises';
import type pg from 'pg';
import { ServiceError } from './http.js';

/** Upper bound for concurrent private calls; matches the model server's `--max-num-seqs 3`. */
export const PRIVATE_INFERENCE_MAX_SLOTS=3;
export interface PrivateInferenceQueueOptions {
  waitMs?:number;pollMs?:number;
  /** Concurrent private calls across every API/Worker session (advisory keys 71012026/1..N). Default 1. */
  slots?:number;
  /** Optional aging: a vision request waiting this long is ordered with text by arrival. Off by default. */
  visionAgingMs?:number;
}
interface QueueLease {connection:pg.PoolClient;release:()=>Promise<void>}
interface QueueConnections {checkout:()=>Promise<pg.PoolClient>;put:(connection:pg.PoolClient,destroy?:boolean)=>void}
/** Multi-slot admission. Holding slot s, a request is admitted only when the
 * unexpired waiters ahead of it (text before vision, then arrival order) fit in
 * the slots no session holds yet; otherwise it gives the slot back and polls.
 * Locks are filtered to this database because advisory keys are per database. */
const SLOT_ADMISSION_SQL=`WITH now AS (SELECT clock_timestamp() AS at),
  queue AS (SELECT q.id,q.queued_at,q.expires_at,
    (q.kind='text' OR ($3::double precision IS NOT NULL AND q.queued_at<=now.at-$3::double precision*interval '1 millisecond')) AS urgent
    FROM business.private_inference_queue q,now)
  SELECT (SELECT count(*)::int FROM queue other,queue current,now
    WHERE current.id=$1 AND other.id<>current.id AND other.expires_at>now.at
    AND ((other.urgent AND NOT current.urgent)
      OR (other.urgent=current.urgent AND (other.queued_at,other.id)<(current.queued_at,current.id)))) AS ahead,
  (SELECT count(*)::int FROM pg_locks
    WHERE locktype='advisory' AND granted AND objsubid=2
    AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
    AND classid::bigint=71012026 AND objid::bigint BETWEEN 1 AND $2::int) AS granted`;
/** Queue rows determine admission; the session lock is the concurrency fence.
 * Pending requests return pooled connections between polls, so the running
 * request can still persist its dispatch/receipt with the same bounded pool. */
async function acquire(connections:QueueConnections,kind:'text'|'vision',signal:AbortSignal,
  options:PrivateInferenceQueueOptions={}):Promise<QueueLease> {
  const waitMs=options.waitMs??60_000,pollMs=options.pollMs??100,slots=options.slots??1,agingMs=options.visionAgingMs;
  if(!Number.isInteger(waitMs)||waitMs<0||waitMs>300_000||!Number.isInteger(pollMs)||pollMs<1||
    !Number.isInteger(slots)||slots<1||slots>PRIVATE_INFERENCE_MAX_SLOTS||
    (agingMs!==undefined&&(!Number.isInteger(agingMs)||agingMs<1||agingMs>300_000)))throw new ServiceError('qwen_invalid_queue_budget');
  // The single-slot path is unchanged so existing deployments keep the exact queue protocol.
  const single=slots===1&&agingMs===undefined;
  signal.throwIfAborted();const id=randomUUID(),deadline=Date.now()+waitMs;
  let connection:pg.PoolClient|undefined,locked=false,held=0,handedOff=false,attempted=false;
  const broken=new AbortController(),onError=()=>broken.abort();
  const combined=AbortSignal.any([signal,broken.signal]);
  const checkout=async()=>{connection=await connections.checkout();connection.on('error',onError);};
  const put=(destroy=false)=>{if(connection){connection.removeListener('error',onError);connections.put(connection,destroy);connection=undefined;}};
  const unlockSlot=(target:pg.PoolClient,slot:number)=>target.query('SELECT pg_advisory_unlock(71012026, $1::int)',[slot]);
  try {
    await checkout();
    await connection!.query(`INSERT INTO business.private_inference_queue(id,kind,expires_at)
      VALUES($1,$2,clock_timestamp()+($3::double precision*interval '1 millisecond'))`,[id,kind,waitMs+5000]);
    put();
    while(true){
      combined.throwIfAborted();
      if(attempted&&Date.now()>=deadline)throw new ServiceError('qwen_busy',true,2000);
      attempted=true;await checkout();combined.throwIfAborted();
      if(single){
        const result=await connection!.query('SELECT pg_try_advisory_lock(71012026, 1) AS locked');
        locked=result.rows[0]?.locked===true;
        if(locked){
          const priority=await connection!.query(`SELECT EXISTS(
          SELECT 1 FROM business.private_inference_queue other,business.private_inference_queue current
          WHERE current.id=$1 AND other.id<>current.id AND other.expires_at>clock_timestamp()
          AND ((other.kind='text' AND current.kind='vision')
            OR (other.kind=current.kind AND (other.queued_at,other.id)<(current.queued_at,current.id)))
        ) AS blocked`,[id]);
          if(!priority.rows[0]?.blocked){
            await connection!.query('DELETE FROM business.private_inference_queue WHERE id=$1 OR expires_at<=clock_timestamp()',[id]);
            combined.throwIfAborted();
            const active=connection!;active.removeListener('error',onError);connection=undefined;handedOff=true;
            return {connection:active,release:async()=>{await active.query('SELECT pg_advisory_unlock(71012026, 1)');}};
          }
          await connection!.query('SELECT pg_advisory_unlock(71012026, 1)');locked=false;
        }
      } else {
        for(let slot=1;slot<=slots&&!held;slot++){
          const result=await connection!.query('SELECT pg_try_advisory_lock(71012026, $1::int) AS locked',[slot]);
          if(result.rows[0]?.locked===true){held=slot;locked=true;}
        }
        if(held){
          const state=(await connection!.query(SLOT_ADMISSION_SQL,[id,slots,agingMs??null])).rows[0];
          const ahead=state?.ahead,granted=state?.granted;
          // The caller's own lock is always counted; anything else fails closed by waiting.
          if(Number.isInteger(ahead)&&Number.isInteger(granted)&&granted>=1&&granted<=slots&&ahead<=slots-granted){
            await connection!.query('DELETE FROM business.private_inference_queue WHERE id=$1 OR expires_at<=clock_timestamp()',[id]);
            combined.throwIfAborted();
            const active=connection!,slot=held;active.removeListener('error',onError);connection=undefined;handedOff=true;
            return {connection:active,release:async()=>{await unlockSlot(active,slot);}};
          }
          await unlockSlot(connection!,held);held=0;locked=false;
        }
      }
      put();
      if(Date.now()>=deadline)throw new ServiceError('qwen_busy',true,2000);
      await sleep(Math.min(pollMs,Math.max(1,deadline-Date.now())),undefined,{signal:combined});
    }
  } catch(error){
    if(connection&&locked)try{
      if(single)await connection.query('SELECT pg_advisory_unlock(71012026, 1)');else await unlockSlot(connection,held);
      locked=false;held=0;
    }catch{ /* destroyed below */ }
    put(locked||broken.signal.aborted);throw error;
  } finally {
    if(!handedOff){
      // A database failure can leave only an expiring queue row, never a leased
      // pooled session. Cleanup is best-effort because it cannot release locks.
      try{await checkout();await connection!.query('DELETE FROM business.private_inference_queue WHERE id=$1',[id]);put();}catch{put(true);}
    }
  }
}
export async function acquirePrivateInferenceFromPool(pool:pg.Pool,kind:'text'|'vision',signal:AbortSignal,options:PrivateInferenceQueueOptions={}):Promise<QueueLease>{
  return acquire({checkout:()=>pool.connect(),put:(connection,destroy)=>connection.release(destroy)},kind,signal,options);
}
/** Explicit-session variant for transactions, integration probes and callers
 * which own their connection. The caller must destroy it after a DB failure. */
export async function acquirePrivateInference(connection:pg.PoolClient,kind:'text'|'vision',signal:AbortSignal,options:PrivateInferenceQueueOptions={}):Promise<()=>Promise<void>>{
  return (await acquire({checkout:async()=>connection,put:()=>{}},kind,signal,options)).release;
}
