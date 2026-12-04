
export function logEvent(code:string, fields:Record<string,unknown>={}) {
  // `diagnostic` and `platformCode` are fixed identifiers (a schema value, a platform error code), never message text.
  // `route` is a Fastify route template (`routeOptions.url`), never a request URL; `edgeRequestId` is the validated Nginx request id.
  const keys=new Set(['requestId','workId','caseId','state','count','durationMs','port','diagnostic','platformCode','method','route','status','edgeRequestId','poolWaiting']);
  console.log(JSON.stringify({code,...Object.fromEntries(Object.entries(fields).filter(([k,v])=>keys.has(k)&&['string','number','boolean'].includes(typeof v)))}));
}
