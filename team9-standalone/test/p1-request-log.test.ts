import test from 'node:test';
import assert from 'node:assert/strict';
import Fastify from 'fastify';
import {AppError} from '../packages/server/src/shared/errors.js';
import {SLOW_REQUEST_MS,logRequestError,logSlowRequest,platformCode,requestFacts} from '../packages/server/src/runtime/request-log.js';

const caseId='0b7a3c1e-0000-4000-8000-000000000001',documentId='0b7a3c1e-0000-4000-8000-000000000002';
const edge='3f2b9c1d4e5f60718293a4b5c6d7e8f9';

async function captured(run:()=>Promise<void>){
  const lines:string[]=[],original=console.log;
  console.log=(...args:unknown[])=>{lines.push(args.map(String).join(' '));};
  try{await run();}finally{console.log=original;}
  return lines.map(line=>JSON.parse(line) as Record<string,unknown>);
}

test('a failed request logs the route template, method, status, duration and edge id, never ids, query, body or the message',async()=>{
  const app=Fastify({logger:false});
  app.setErrorHandler((error:any,request,reply)=>{
    const status=error instanceof AppError?error.status:500,code=error instanceof AppError?error.code:'request_failed';
    logRequestError(request,status,reply.elapsedTime,code,error instanceof AppError?undefined:error,3);
    reply.code(status).send({error:{code}});
  });
  app.post('/api/cases/:caseId/documents/:documentId/fields',async()=>{
    throw Object.assign(new Error(`canceling statement due to statement timeout; case ${caseId} secret-body-text`),{code:'57014'});
  });
  app.get('/api/cases/:caseId/review',async()=>{throw new AppError(409,'index_not_ready');});
  try{
    const lines=await captured(async()=>{
      const failed=await app.inject({method:'POST',url:`/api/cases/${caseId}/documents/${documentId}/fields?token=query-secret`,
        headers:{'x-request-id':edge,cookie:'p1-session=cookie-secret'},payload:{text:'secret-body-text'}});
      assert.equal(failed.statusCode,500);
      const conflict=await app.inject({method:'GET',url:`/api/cases/${caseId}/review`,headers:{'x-request-id':'forged id\n{"code":"x"}'}});
      assert.equal(conflict.statusCode,409);
    });
    assert.equal(lines.length,2);
    const [failure,conflict]=lines;
    assert.equal(failure!.code,'p1_request_error');assert.equal(failure!.state,'request_failed');
    assert.equal(failure!.route,'/api/cases/:caseId/documents/:documentId/fields');
    assert.equal(failure!.method,'POST');assert.equal(failure!.status,500);assert.equal(failure!.platformCode,'57014');
    assert.equal(failure!.edgeRequestId,edge);assert.equal(failure!.poolWaiting,3);
    assert.equal(typeof failure!.durationMs,'number');assert.match(String(failure!.requestId),/^req-/);
    assert.deepEqual(conflict,{code:'p1_request_error',requestId:conflict!.requestId,method:'GET',route:'/api/cases/:caseId/review',status:409,durationMs:conflict!.durationMs,state:'index_not_ready',poolWaiting:3});
    const text=JSON.stringify(lines);
    for(const secret of [caseId,documentId,'query-secret','cookie-secret','secret-body-text','statement timeout','forged'])assert.equal(text.includes(secret),false,secret);
  }finally{await app.close();}
});

test('only fixed platform identifiers are logged for unclassified failures',()=>{
  assert.equal(platformCode(Object.assign(new Error('deadlock detected on relation business.cases'),{code:'40P01'})),'40P01');
  assert.equal(platformCode(Object.assign(new Error('x'),{code:'FST_ERR_CTP_INVALID_JSON_BODY'})),'FST_ERR_CTP_INVALID_JSON_BODY');
  assert.equal(platformCode(new Error('timeout exceeded when trying to connect')),'pool_connect_timeout');
  assert.equal(platformCode(new Error('Connection terminated due to connection timeout')),'db_connect_timeout');
  for(const error of [new Error('provider said: secret'),Object.assign(new Error('x'),{code:'has space'}),Object.assign(new Error('x'),{code:'lower_case_message'}),
    Object.assign(new Error('x'),{code:12}),null,undefined,'string'])assert.equal(platformCode(error),undefined);
});

test('slow completions log one line from the threshold on; unmatched routes and unknown methods stay generic',async()=>{
  const request={id:'req-7',method:'GET',headers:{'x-request-id':edge},routeOptions:{url:'/api/auth/session'}};
  const lines=await captured(async()=>{
    logSlowRequest(request,200,SLOW_REQUEST_MS-1,0);
    logSlowRequest(request,200,SLOW_REQUEST_MS+512.4,5);
    logSlowRequest({id:'req-8',method:'PROPFIND',headers:{},routeOptions:{}},404,SLOW_REQUEST_MS,0);
  });
  assert.deepEqual(lines,[
    {code:'p1_request_slow',requestId:'req-7',method:'GET',route:'/api/auth/session',status:200,durationMs:SLOW_REQUEST_MS+512,edgeRequestId:edge,poolWaiting:5},
    {code:'p1_request_slow',requestId:'req-8',method:'OTHER',route:'unmatched',status:404,durationMs:SLOW_REQUEST_MS,poolWaiting:0},
  ]);
  assert.deepEqual(requestFacts({method:'GET',headers:{'x-request-id':edge.toUpperCase()}},200,Number.NaN),{requestId:undefined,method:'GET',route:'unmatched',status:200,durationMs:0});
});
