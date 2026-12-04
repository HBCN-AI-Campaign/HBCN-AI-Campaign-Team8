import {logEvent} from './logging.js';

/** Requests at or above this duration get one `p1_request_slow` line, whatever their status. */
export const SLOW_REQUEST_MS=2000;
const METHODS=new Set(['GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS']);
// Nginx `$request_id` (forwarded as X-Request-ID) is 32 lowercase hex characters; other values are dropped.
const EDGE_REQUEST_ID=/^[0-9a-f]{32}$/;
// SQLSTATE, Node and Fastify codes are fixed identifiers. Error messages are never logged.
const PLATFORM_CODE=/^[A-Z0-9_]{2,64}$/;

interface RequestLike {id?:unknown;method?:unknown;headers?:Record<string,unknown>;routeOptions?:{url?:unknown}}

/**
 * Attribution fields shared by request logs: the route template (`/api/cases/:caseId/...`), never
 * the request URL, so ids and query strings stay out of logs; bodies and headers are never read
 * except the validated edge request id.
 */
export function requestFacts(request:RequestLike,status:number,elapsedMs:number){
  const route=typeof request.routeOptions?.url==='string'?request.routeOptions.url:'unmatched';
  const method=typeof request.method==='string'&&METHODS.has(request.method)?request.method:'OTHER';
  const edge=request.headers?.['x-request-id'];
  return {requestId:typeof request.id==='string'?request.id:undefined,method,route,status,
    durationMs:Math.max(0,Math.round(Number.isFinite(elapsedMs)?elapsedMs:0)),
    ...(typeof edge==='string'&&EDGE_REQUEST_ID.test(edge)?{edgeRequestId:edge}:{})};
}

/** A fixed identifier for an unclassified failure, e.g. SQLSTATE 57014 (statement timeout). */
export function platformCode(error:unknown):string|undefined{
  // pg-pool raises these without a code; name them by a fixed label instead of logging the message.
  if(error instanceof Error&&error.message==='timeout exceeded when trying to connect')return 'pool_connect_timeout';
  if(error instanceof Error&&error.message==='Connection terminated due to connection timeout')return 'db_connect_timeout';
  const code=(error as {code?:unknown}|null)?.code;
  return typeof code==='string'&&PLATFORM_CODE.test(code)?code:undefined;
}

export function logRequestError(request:RequestLike,status:number,elapsedMs:number,state:string,error:unknown,poolWaiting?:number){
  const classified=platformCode(error);
  logEvent('p1_request_error',{...requestFacts(request,status,elapsedMs),state,...(classified?{platformCode:classified}:{}),...(poolWaiting===undefined?{}:{poolWaiting})});
}

export function logSlowRequest(request:RequestLike,status:number,elapsedMs:number,poolWaiting?:number){
  if(!(elapsedMs>=SLOW_REQUEST_MS))return;
  logEvent('p1_request_slow',{...requestFacts(request,status,elapsedMs),...(poolWaiting===undefined?{}:{poolWaiting})});
}
