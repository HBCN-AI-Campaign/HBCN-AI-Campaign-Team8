import { AgentCard, Role, SendMessageRequest, SendMessageResponse, Task, TaskState } from '@a2a-js/sdk';
import { DefaultRequestHandler, ServerCallContext, type AgentExecutor, type ExecutionEventBus, type RequestContext, type TaskStore } from '@a2a-js/sdk/server';
import { RestRequestMalformedError, RestTaskNotFoundError, RestUnsupportedOperationError, RestVersionNotSupportedError, restStatusFor, toRestErrorBody } from '@a2a-js/sdk/errors';
import type { FastifyInstance, FastifyReply, FastifyRequest } from 'fastify';
import type { Pool } from 'pg';
import { z } from 'zod';
import { CASE_ASSIST_EVIDENCE_SKILL, CaseAssistEvidenceRequestSchema, type CaseAssistEvidenceRequest } from '@hsbc/contracts/case-assistant';
import { locatePassages } from '../../agents/document-evidence/locate-passages.js';
import { connectDocumentTools } from '../mcp/document-client.js';
import { serviceTokenSigner, serviceTokenVerifier } from '../service-token.js';
import { AppError } from '../../shared/errors.js';
import { CASE_ASSIST_EVIDENCE_SERVICE, CASE_ASSIST_WORKER_SERVICE, type CaseAssistEvidenceApiConfig } from '../../modules/case-assistant/evidence-config.js';

export const DOCUMENT_EVIDENCE_A2A_PATH='/internal/a2a';
const IDENTITY='evidence.turnId';
const TASK_DEADLINE_MS=8000;

/** One skill, blocking request/response, no streaming or push. Served only behind authentication on the internal path. */
export function documentEvidenceAgentCard(baseUrl:string):AgentCard {
  return AgentCard.fromJSON({name:'Document evidence agent',version:'1.0.0',
    description:'Locates passages of one authorized case file and returns page and anchor references only.',
    supportedInterfaces:[{url:`${baseUrl}${DOCUMENT_EVIDENCE_A2A_PATH}`,protocolBinding:'HTTP+JSON',protocolVersion:'1.0'}],
    capabilities:{streaming:false,pushNotifications:false},defaultInputModes:['text/plain'],defaultOutputModes:['application/json'],
    securitySchemes:{bearer:{httpAuthSecurityScheme:{scheme:'bearer',bearerFormat:'JWT'}}},
    securityRequirements:[{schemes:{bearer:{list:[]}}}],
    skills:[{id:CASE_ASSIST_EVIDENCE_SKILL,name:'Locate passages',description:'Search one file through the document tools and confirm each hit at its anchor.',tags:['evidence']}],
  });
}
export const evidenceMessageId=(turnId:string)=>`case-assist-evidence:${turnId}`;

/** Persists the protocol task without message history, so the query never rests in the database. */
class EvidenceTaskStore implements TaskStore {
  constructor(private readonly pool:Pool){}
  async save(task:Task){
    const turnId=z.uuid().parse(task.metadata?.turnId);
    const stored=Task.toJSON({...task,history:[]});
    await this.pool.query(`INSERT INTO business.case_assistant_evidence_tasks(id,turn_id,context_id,state,task) VALUES($1,$2,$3,$4,$5)
      ON CONFLICT(id) DO UPDATE SET state=EXCLUDED.state,task=EXCLUDED.task,updated_at=now() WHERE business.case_assistant_evidence_tasks.turn_id=EXCLUDED.turn_id`,
      [task.id,turnId,task.contextId,TaskState[task.status?.state??TaskState.TASK_STATE_UNSPECIFIED],JSON.stringify(stored)]);
  }
  async load(taskId:string){
    const row=(await this.pool.query('SELECT task FROM business.case_assistant_evidence_tasks WHERE id=$1',[taskId])).rows[0];
    return row?Task.fromJSON(row.task):undefined;
  }
  async list():Promise<never>{throw new RestUnsupportedOperationError();}
}

interface Grant {delegationId:string;documentId:string;parseRevision:string;caseId:string;caseRevision:number}
async function turnGrant(pool:Pool,turnId:string):Promise<Grant|undefined>{
  const row=(await pool.query(`SELECT g.delegation_id,g.document_id,g.parse_revision,d.case_id,d.case_revision FROM business.case_assistant_evidence_grants g
    JOIN business.document_tool_delegations d ON d.id=g.delegation_id WHERE g.turn_id=$1`,[turnId])).rows[0];
  return row?{delegationId:row.delegation_id,documentId:row.document_id,parseRevision:row.parse_revision,caseId:row.case_id,caseRevision:row.case_revision}:undefined;
}

/** Runs inside the API process, bounded: no model, no writes besides its task record, at most four read-only tool calls. */
class DocumentEvidenceExecutor implements AgentExecutor {
  constructor(private readonly pool:Pool,private readonly config:CaseAssistEvidenceApiConfig,private readonly sign:(claims:Record<string,string>)=>Promise<string>){}
  async execute(context:RequestContext,bus:ExecutionEventBus){
    const turnId=context.context.state.get(IDENTITY) as string;
    const base={id:context.taskId,contextId:context.contextId,artifacts:[],history:[]};
    const finish=(state:TaskState,metadata:Record<string,unknown>)=>{
      bus.publish({kind:'statusUpdate',data:{taskId:context.taskId,contextId:context.contextId,status:{state,timestamp:new Date().toISOString(),message:undefined},metadata}});
      bus.finished();
    };
    bus.publish({kind:'task',data:Task.fromJSON({...base,status:{state:'TASK_STATE_WORKING',timestamp:new Date().toISOString()},metadata:{turnId}})});
    const request=JSON.parse(String(context.userMessage.parts[0]!.content!.value)) as CaseAssistEvidenceRequest;
    const grant=await turnGrant(this.pool,turnId);
    if(!grant||grant.documentId!==request.documentId||grant.parseRevision!==request.parseRevision||grant.caseId!==request.caseId||grant.caseRevision!==request.revision){
      finish(TaskState.TASK_STATE_REJECTED,{turnId,tools:[],errorCode:'evidence_scope_denied'});return;
    }
    const abort=AbortSignal.timeout(TASK_DEADLINE_MS);
    let tools:Awaited<ReturnType<typeof connectDocumentTools>>|undefined;
    try{
      tools=await connectDocumentTools(this.config.mcp.url,await this.sign({delegationId:grant.delegationId}),abort);
      const located=await locatePassages(request,tools);
      bus.publish({kind:'artifactUpdate',data:{taskId:context.taskId,contextId:context.contextId,append:false,lastChunk:true,metadata:undefined,
        artifact:{artifactId:`evidence:${turnId}`,name:'passage_references',description:'Page and anchor references; no file text.',
          parts:[{content:{$case:'data',value:{references:located.references}},metadata:undefined,filename:'',mediaType:'application/json'}],metadata:undefined,extensions:[]}}});
      finish(located.errorCode?TaskState.TASK_STATE_FAILED:TaskState.TASK_STATE_COMPLETED,{turnId,tools:located.tools,errorCode:located.errorCode});
    }catch(error){
      // The MCP route answers 401/403 when the delegation is revoked, expired or out of scope.
      const status=(error as {status?:unknown})?.status;
      finish(TaskState.TASK_STATE_FAILED,{turnId,tools:[],errorCode:abort.aborted?'evidence_deadline_exceeded':status===401||status===403?'document_tools_denied':'document_tools_unreachable'});
    }finally{await tools?.close().catch(()=>undefined);}
  }
  async cancelTask():Promise<never>{throw new RestUnsupportedOperationError();}
}

/** Validates the request before the SDK sees it: one JSON text part bound to the caller's own turn. */
function acceptedRequest(raw:unknown,turnId:string):SendMessageRequest {
  let request:SendMessageRequest;
  try{request=SendMessageRequest.fromJSON(raw);}catch{throw new RestRequestMalformedError();}
  const message=request.message,part=message?.parts[0]?.content;
  if(!message||message.messageId!==evidenceMessageId(turnId)||message.role!==Role.ROLE_USER||message.taskId||message.contextId||request.tenant||
    message.parts.length!==1||part?.$case!=='text'||request.configuration?.returnImmediately||request.configuration?.taskPushNotificationConfig)throw new RestRequestMalformedError();
  let body:CaseAssistEvidenceRequest;
  try{body=CaseAssistEvidenceRequestSchema.parse(JSON.parse(part.value));}catch{throw new RestRequestMalformedError();}
  if(body.turnId!==turnId)throw new RestRequestMalformedError();
  return request;
}

export async function registerDocumentEvidenceA2A(app:FastifyInstance,pool:Pool,config:CaseAssistEvidenceApiConfig,publicBaseUrl:string){
  const verify=await serviceTokenVerifier(config.publicKey,{issuer:config.issuer,audience:config.audience,subject:CASE_ASSIST_WORKER_SERVICE});
  const sign=await serviceTokenSigner(config.mcp.privateKey,{issuer:config.mcp.issuer,audience:config.mcp.audience,subject:CASE_ASSIST_EVIDENCE_SERVICE});
  const card=documentEvidenceAgentCard(publicBaseUrl),store=new EvidenceTaskStore(pool);
  const handler=new DefaultRequestHandler(card,store,new DocumentEvidenceExecutor(pool,config,sign));
  const authenticate=async(request:FastifyRequest,versioned:boolean)=>{
    const payload=await verify(request.headers.authorization);
    const turnId=z.uuid().safeParse(payload.turnId);
    if(!turnId.success)throw new AppError(401,'invalid_service_credential');
    if(versioned&&request.headers['a2a-version']!=='1.0')throw new RestVersionNotSupportedError();
    return new ServerCallContext({requestedVersion:'1.0',user:{isAuthenticated:true,userName:CASE_ASSIST_WORKER_SERVICE},state:new Map([[IDENTITY,turnId.data]])});
  };
  const wrap=(operation:(request:FastifyRequest,reply:FastifyReply)=>Promise<unknown>)=>async(request:FastifyRequest,reply:FastifyReply)=>{
    try{reply.type('application/a2a+json');return await operation(request,reply);}
    catch(error){
      if(error instanceof AppError)return reply.code(error.status).send({error:error.code});
      const status=restStatusFor(error);
      return reply.code(status).send(toRestErrorBody(error,status));
    }
  };
  await app.register(async scoped=>{
    scoped.addHook('onRequest',async request=>{
      const host=(request.headers.host??'').toLowerCase().replace(/:\d+$/,'');
      if(!config.allowedHosts.includes(host))throw new AppError(403,'host_not_allowed');
      if(request.headers.origin)throw new AppError(403,'browser_origin_not_allowed');
    });
    if(!scoped.hasContentTypeParser('application/a2a+json')){
      const json=scoped.getDefaultJsonParser('error','error');
      scoped.addContentTypeParser('application/a2a+json',{parseAs:'string'},(request,body,done)=>json(request,String(body),done));
    }
    scoped.get(`${DOCUMENT_EVIDENCE_A2A_PATH}/.well-known/agent-card.json`,wrap(async request=>{await authenticate(request,false);return AgentCard.toJSON(await handler.getAgentCard());}));
    scoped.post(`${DOCUMENT_EVIDENCE_A2A_PATH}/message::send`,wrap(async request=>{
      const context=await authenticate(request,true),turnId=context.state.get(IDENTITY) as string;
      const accepted=acceptedRequest(request.body,turnId);
      // One task per turn: a replayed or second request never starts another tool run.
      if((await pool.query('SELECT 1 FROM business.case_assistant_evidence_tasks WHERE turn_id=$1',[turnId])).rowCount)throw new AppError(409,'evidence_task_exists');
      const result=await handler.sendMessage(accepted,context);
      if(!('status' in result))throw new RestRequestMalformedError();
      return SendMessageResponse.toJSON({payload:{$case:'task',value:result as Task}});
    }));
    scoped.get(`${DOCUMENT_EVIDENCE_A2A_PATH}/tasks/:id`,wrap(async request=>{
      const context=await authenticate(request,true);
      const task=await store.load((request.params as {id:string}).id);
      if(!task||task.metadata?.turnId!==context.state.get(IDENTITY))throw new RestTaskNotFoundError();
      return Task.toJSON(task);
    }));
  });
}
