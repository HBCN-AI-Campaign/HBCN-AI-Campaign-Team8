import { AgentCard, SendMessageRequest, TaskState, type Task } from '@a2a-js/sdk';
import { ClientFactory, RestTransportFactory } from '@a2a-js/sdk/client';
import { CASE_ASSIST_EVIDENCE_SKILL, CaseAssistEvidenceArtifactSchema, CaseAssistEvidenceTaskMetadataSchema,
  type CaseAssistEvidenceReference, type CaseAssistEvidenceRequest, type CaseAssistToolCall } from '@hsbc/contracts/case-assistant';
import { serviceTokenSigner } from '../service-token.js';
import { CASE_ASSIST_WORKER_SERVICE, type CaseAssistEvidenceWorkerConfig } from '../../modules/case-assistant/evidence-config.js';

export interface EvidenceTaskOutcome {
  taskId:string|null;contextId:string|null;taskState:string|null;
  references:CaseAssistEvidenceReference[];tools:CaseAssistToolCall[];errorCode:string|null;
}
export type DocumentEvidenceClient=(request:CaseAssistEvidenceRequest,signal:AbortSignal)=>Promise<EvidenceTaskOutcome>;

/** The card is built from server configuration; nothing is discovered from a remote address. */
function card(url:string){
  return AgentCard.fromJSON({name:'Document evidence agent',version:'1.0.0',description:'Internal document evidence agent.',
    supportedInterfaces:[{url,protocolBinding:'HTTP+JSON',protocolVersion:'1.0'}],capabilities:{streaming:false,pushNotifications:false},
    defaultInputModes:['text/plain'],defaultOutputModes:['application/json'],
    skills:[{id:CASE_ASSIST_EVIDENCE_SKILL,name:'Locate passages',description:'Locate passages of one file.',tags:['evidence']}]});
}
function outcome(task:Task):EvidenceTaskOutcome {
  const state=task.status?.state??TaskState.TASK_STATE_UNSPECIFIED;
  const metadata=CaseAssistEvidenceTaskMetadataSchema.safeParse(task.metadata);
  const data=task.artifacts[0]?.parts[0]?.content;
  const artifact=data?.$case==='data'?CaseAssistEvidenceArtifactSchema.safeParse(data.value):undefined;
  const base={taskId:task.id,contextId:task.contextId,taskState:TaskState[state] ?? null};
  if(!metadata.success)return {...base,references:[],tools:[],errorCode:'evidence_task_invalid'};
  if(state!==TaskState.TASK_STATE_COMPLETED)return {...base,references:[],tools:metadata.data.tools,errorCode:metadata.data.errorCode??'evidence_task_incomplete'};
  if(!artifact?.success)return {...base,references:[],tools:metadata.data.tools,errorCode:'evidence_artifact_invalid'};
  return {...base,references:artifact.data.references,tools:metadata.data.tools,errorCode:null};
}

/** Official SDK REST client. Blocking SendMessage; one message per turn, its id bound to the turn. */
export async function documentEvidenceClient(config:CaseAssistEvidenceWorkerConfig):Promise<DocumentEvidenceClient> {
  const sign=await serviceTokenSigner(config.privateKey,{issuer:config.issuer,audience:config.audience,subject:CASE_ASSIST_WORKER_SERVICE});
  const client=await new ClientFactory({transports:[new RestTransportFactory()]}).createFromAgentCard(card(config.url));
  return async(request,signal)=>{
    const message=SendMessageRequest.fromJSON({message:{messageId:`case-assist-evidence:${request.turnId}`,role:'ROLE_USER',parts:[{text:JSON.stringify(request)}]}});
    const result=await client.sendMessage(message,{signal:AbortSignal.any([signal,AbortSignal.timeout(config.timeoutMs)]),
      serviceParameters:{Authorization:`Bearer ${await sign({turnId:request.turnId})}`}});
    if(!('status' in result))return {taskId:null,contextId:null,taskState:null,references:[],tools:[],errorCode:'evidence_task_invalid'};
    return outcome(result as Task);
  };
}
