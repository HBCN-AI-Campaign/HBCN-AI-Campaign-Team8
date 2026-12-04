import test from 'node:test';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {exportPKCS8,exportSPKI,generateKeyPair,SignJWT} from 'jose';
import {CaseAssistEvidenceReferenceSchema,CaseAssistEvidenceRequestSchema,CaseAssistTraceEventSchema} from '../packages/contracts/src/case-assistant.js';
import {CASE_ASSIST_WORKER_SERVICE,loadCaseAssistEvidenceApiConfig,loadCaseAssistEvidenceWorkerConfig} from '../packages/server/src/modules/case-assistant/evidence-config.js';
import {bestAnchor,locatePassages,type EvidenceToolPort} from '../packages/server/src/agents/document-evidence/locate-passages.js';
import {serviceTokenSigner,serviceTokenVerifier} from '../packages/server/src/protocols/service-token.js';
import {traceSteps} from '../packages/server/src/modules/case-assistant/service.js';

const ids={turnId:randomUUID(),caseId:randomUUID(),documentId:randomUUID(),parseRevision:randomUUID()};
const request={...ids,revision:3,query:'Borrower: Synthetic Cedar Limited'};
const sha='a'.repeat(64);
const chunk=(id:string,extra:Record<string,unknown>={})=>({id,documentVersionId:ids.documentId,parseRevision:ids.parseRevision,textSha256:sha,text:'Borrower: Synthetic Cedar Limited',pageNumbers:[2],anchorIds:[`anchor-${id}`],...extra});

test('evidence contracts accept references only and bounded trace events',()=>{
  assert(CaseAssistEvidenceRequestSchema.safeParse(request).success);
  assert(!CaseAssistEvidenceRequestSchema.safeParse({...request,delegationId:randomUUID()}).success,'the caller never names a delegation');
  const ref={documentId:ids.documentId,parseRevision:ids.parseRevision,chunkId:'c1',pageNumber:2,anchorId:'a1',textSha256:sha};
  assert(CaseAssistEvidenceReferenceSchema.safeParse(ref).success);
  assert(!CaseAssistEvidenceReferenceSchema.safeParse({...ref,text:'Borrower'}).success,'a reference carries no text');
  assert(!CaseAssistEvidenceReferenceSchema.safeParse({...ref,sourceNodeId:'n1'}).success,'exactly one locator');
  assert(!CaseAssistTraceEventSchema.safeParse({kind:'agent',step:'model',status:'completed',durationMs:10,errorCode:null,output:'answer'}).success,'no content in trace events');
});

test('evidence configuration is off by default and complete or refused when on',async()=>{
  const documents={mcp:{issuer:'i',audience:'a'},reader:true,search:true};
  assert.equal(loadCaseAssistEvidenceApiConfig({},documents,3000),undefined);
  assert.equal(loadCaseAssistEvidenceWorkerConfig({P4_CASE_ASSISTANT_EVIDENCE_ENABLED:'false'}),undefined);
  assert.throws(()=>loadCaseAssistEvidenceApiConfig({P4_CASE_ASSISTANT_EVIDENCE_ENABLED:'true'},documents,3000),/requires_assistant/);
  assert.throws(()=>loadCaseAssistEvidenceApiConfig({P4_CASE_ASSISTANT_EVIDENCE_ENABLED:'yes',P4_CASE_ASSISTANT_ENABLED:'true'},documents,3000),/flag_invalid/);
  const keys=await generateKeyPair('ES256',{extractable:true});
  const pub=(await exportSPKI(keys.publicKey)).replace(/\n/g,'\\n'),priv=(await exportPKCS8(keys.privateKey)).replace(/\n/g,'\\n');
  const env={P4_CASE_ASSISTANT_EVIDENCE_ENABLED:'true',P4_CASE_ASSISTANT_ENABLED:'true',P4_CASE_ASSISTANT_A2A_ISSUER:'w',P4_CASE_ASSISTANT_A2A_AUDIENCE:'d',
    P4_CASE_ASSISTANT_A2A_PUBLIC_KEY:pub,P4_CASE_ASSISTANT_MCP_PRIVATE_KEY:priv,P4_CASE_ASSISTANT_A2A_ALLOWED_HOSTS:'app-api'};
  assert.throws(()=>loadCaseAssistEvidenceApiConfig(env,{...documents,mcp:undefined},3000),/document_tools_required/);
  assert.throws(()=>loadCaseAssistEvidenceApiConfig(env,{...documents,search:false},3000),/document_tools_required/);
  assert.throws(()=>loadCaseAssistEvidenceApiConfig({...env,P4_CASE_ASSISTANT_A2A_PUBLIC_KEY:''},documents,3000),/configuration_required/);
  assert.throws(()=>loadCaseAssistEvidenceApiConfig({...env,P4_CASE_ASSISTANT_MCP_URL:'http://app-api:3000/internal/mcp'},documents,3000),/mcp_url_invalid/,'MCP stays on loopback');
  assert.throws(()=>loadCaseAssistEvidenceApiConfig({...env,P4_CASE_ASSISTANT_EVIDENCE_GRANT_SECONDS:'3600'},documents,3000),/grant_seconds_invalid/);
  const api=loadCaseAssistEvidenceApiConfig(env,documents,3000)!;
  assert.deepEqual([api.mcp.url,api.allowedHosts.includes('app-api'),api.grantTtlSeconds],['http://127.0.0.1:3000/internal/mcp',true,600]);
  assert(api.publicKey.includes('\n'),'escaped newlines are restored');
  const worker={P4_CASE_ASSISTANT_EVIDENCE_ENABLED:'true',P4_CASE_ASSISTANT_ENABLED:'true',P4_CASE_ASSISTANT_A2A_ISSUER:'w',P4_CASE_ASSISTANT_A2A_AUDIENCE:'d',P4_CASE_ASSISTANT_A2A_PRIVATE_KEY:priv,P4_CASE_ASSISTANT_A2A_URL:'http://app-api:3000/internal/a2a'};
  assert.equal(loadCaseAssistEvidenceWorkerConfig(worker)!.timeoutMs,8000);
  assert.throws(()=>loadCaseAssistEvidenceWorkerConfig({...worker,P4_CASE_ASSISTANT_A2A_URL:'http://app-api:3000/api'}),/a2a_url_invalid/);
  assert.throws(()=>loadCaseAssistEvidenceWorkerConfig({...worker,P4_CASE_ASSISTANT_A2A_TIMEOUT_MS:'60000'}),/timeout_invalid/);
});

test('service tokens bind issuer, audience and subject and expire quickly',async()=>{
  const keys=await generateKeyPair('ES256',{extractable:true});
  const binding={issuer:'w',audience:'d',subject:CASE_ASSIST_WORKER_SERVICE};
  const sign=await serviceTokenSigner(await exportPKCS8(keys.privateKey),binding),verify=await serviceTokenVerifier(await exportSPKI(keys.publicKey),binding);
  const payload=await verify(`Bearer ${await sign({turnId:ids.turnId})}`);
  assert.equal(payload.turnId,ids.turnId);assert(payload.exp!-payload.iat!<=120);
  await assert.rejects(verify(undefined),{code:'service_authentication_required'});
  const other=await serviceTokenSigner(await exportPKCS8(keys.privateKey),{...binding,audience:'other'});
  await assert.rejects(verify(`Bearer ${await other({turnId:ids.turnId})}`),{code:'invalid_service_credential'});
  const long=await new SignJWT({turnId:ids.turnId}).setProtectedHeader({alg:'ES256'}).setIssuer('w').setAudience('d').setSubject(CASE_ASSIST_WORKER_SERVICE).setJti(randomUUID()).setIssuedAt().setExpirationTime('1h').sign(keys.privateKey);
  await assert.rejects(verify(`Bearer ${long}`),{code:'invalid_service_credential'},'a long-lived token is refused');
});

test('locating passages searches once, confirms each hit at its anchor and drops all text',async()=>{
  const calls:Array<{name:string;args:Record<string,unknown>}>=[];
  const tools:EvidenceToolPort={call:async(name,args)=>{
    calls.push({name,args});
    if(name==='search_evidence')return {ok:true,value:{matches:[
      {reason:'mandatory_dependency',chunk:chunk('dep')},{reason:'lexical',chunk:chunk('c1')},{reason:'lexical',chunk:chunk('c1')},
      {reason:'lexical',chunk:chunk('foreign',{documentVersionId:randomUUID()})},{reason:'lexical',chunk:chunk('c2',{pageNumbers:[5]})},{reason:'lexical',chunk:chunk('c3')},
    ]}};
    if(args.anchorId==='anchor-c2')return {ok:false,code:'evidence_integrity_failed'};
    return {ok:true,value:{anchor:{anchor_id:args.anchorId},scope:{parseRevision:ids.parseRevision},regions:[{text:'Borrower'}]}};
  }};
  const located=await locatePassages(request,tools,(()=>{let t=0;return ()=>(t+=5);})());
  assert.deepEqual(calls.map(c=>c.name),['search_evidence','get_evidence','get_evidence','get_evidence'],'one search, at most three confirmations');
  assert.deepEqual(calls.slice(1).map(c=>c.args.anchorId),['anchor-c1','anchor-c2','anchor-c3'],'direct hits before dependencies, duplicates and other files skipped');
  assert.deepEqual(located.references.map(r=>r.chunkId),['c1','c3'],'an unconfirmed anchor is not returned');
  assert.equal(located.errorCode,null);
  assert.deepEqual(located.tools.map(t=>[t.tool,t.status,t.resultCount,t.errorCode]),[['search_evidence','completed',6,null],['get_evidence','completed',1,null],['get_evidence','failed',0,'evidence_integrity_failed'],['get_evidence','completed',1,null]]);
  assert(!JSON.stringify(located).includes('Borrower'),'no file text leaves the agent');
});

test('the anchor of the block that matches the query stands for a multi-block passage',()=>{
  const passage={text:'PUBLIC SYNTHETIC MATERIAL\nGuarantor: Synthetic Oak Limited\nBorrower: Synthetic Cedar Limited',anchorIds:['a-title','a-guarantor','a-borrower']};
  assert.equal(bestAnchor(passage,'Borrower: Synthetic Cedar Limited'),'a-borrower','an exact line wins');
  assert.equal(bestAnchor(passage,'who is the guarantor oak'),'a-guarantor','otherwise the line with most query terms');
  assert.equal(bestAnchor(passage,'金额'),'a-title','no match falls back to the first anchor');
  assert.equal(bestAnchor({...passage,anchorIds:['a1','a2']},'Borrower'),'a1','an unknown layout keeps the first anchor');
});

test('a refused search ends the task with its code and no references',async()=>{
  const located=await locatePassages(request,{call:async()=>({ok:false,code:'scope_denied'})});
  assert.deepEqual([located.references,located.errorCode,located.tools.length],[[],'scope_denied',1]);
  const thrown=await locatePassages(request,{call:async()=>{throw new Error('socket');}});
  assert.equal(thrown.errorCode,'tool_unreachable');
});

test('trace keeps the latest state of each step in start order and closes steps of an ended turn',()=>{
  const at=(s:number)=>new Date(Date.UTC(2026,10,21,0,0,s));
  const agent=(step:'accept'|'privacy'|'model',status:'running'|'completed',durationMs:number|null=null)=>({kind:'agent',step,status,durationMs,errorCode:null});
  const events=[agent('accept','completed'),agent('privacy','running'),agent('privacy','completed',120),agent('model','running'),{kind:'agent',step:'model',status:'completed',durationMs:900,errorCode:null,prompt:'x'}]
    .map((body,i)=>({body,created_at:at(i)}));
  const running=traceSteps(events,'running');
  assert.deepEqual(running.map(s=>[s.step,s.status]),[['accept','completed'],['privacy','completed'],['model','running']],'an invalid event is ignored');
  assert.deepEqual(traceSteps(events,'failed').map(s=>s.status),['completed','completed','failed'],'a step left running by an ended turn did not finish');
});
