/** Delegation service id of the document evidence agent when it calls the document MCP tools. */
export const CASE_ASSIST_EVIDENCE_SERVICE='case-assistant-evidence';
/** A2A token subject of the case assistant worker. */
export const CASE_ASSIST_WORKER_SERVICE='case-assistant-worker';

interface Shared {issuer:string;audience:string}
export interface CaseAssistEvidenceApiConfig extends Shared {
  /** Verifies the worker's A2A tokens. */
  publicKey:string;
  /** Hostnames the internal A2A route answers to, besides loopback. */
  allowedHosts:string[];
  /** Signs the agent's MCP tokens; pairs with P2_MCP_PUBLIC_KEY. */
  mcp:{privateKey:string;issuer:string;audience:string;url:string};
  grantTtlSeconds:number;
}
export interface CaseAssistEvidenceWorkerConfig extends Shared {privateKey:string;url:string;timeoutMs:number}

const LOOPBACK=['127.0.0.1','localhost','[::1]'];
const flag=(env:NodeJS.ProcessEnv)=>{
  const value=env.P4_CASE_ASSISTANT_EVIDENCE_ENABLED;
  if(value===undefined||value==='false')return false;
  if(value!=='true')throw new Error('case_assistant_evidence_flag_invalid');
  if(env.P4_CASE_ASSISTANT_ENABLED!=='true')throw new Error('case_assistant_evidence_requires_assistant');
  return true;
};
const pem=(value:string|undefined,kind:'PUBLIC'|'PRIVATE')=>{
  const text=value?.replace(/\\n/g,'\n').trim();
  return text&&text.startsWith(`-----BEGIN ${kind} KEY-----`)&&text.endsWith(`-----END ${kind} KEY-----`)?text:undefined;
};
const shared=(env:NodeJS.ProcessEnv):Shared|undefined=>{
  const issuer=env.P4_CASE_ASSISTANT_A2A_ISSUER?.trim(),audience=env.P4_CASE_ASSISTANT_A2A_AUDIENCE?.trim();
  return issuer&&audience?{issuer,audience}:undefined;
};

/** Default off. When on, every value is required and document MCP, reader and search must already be on. */
export function loadCaseAssistEvidenceApiConfig(env:NodeJS.ProcessEnv,documents:{mcp?:{issuer:string;audience:string};reader:boolean;search:boolean},port:number):CaseAssistEvidenceApiConfig|undefined {
  if(!flag(env))return;
  if(!documents.mcp||!documents.reader||!documents.search)throw new Error('case_assistant_evidence_document_tools_required');
  const common=shared(env),publicKey=pem(env.P4_CASE_ASSISTANT_A2A_PUBLIC_KEY,'PUBLIC'),privateKey=pem(env.P4_CASE_ASSISTANT_MCP_PRIVATE_KEY,'PRIVATE');
  if(!common||!publicKey||!privateKey)throw new Error('case_assistant_evidence_configuration_required');
  const allowedHosts=(env.P4_CASE_ASSISTANT_A2A_ALLOWED_HOSTS??'').split(',').map(host=>host.trim().toLowerCase()).filter(Boolean);
  if(allowedHosts.some(host=>!/^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$/.test(host)))throw new Error('case_assistant_evidence_hosts_invalid');
  // The agent reaches MCP over loopback only; the MCP route itself refuses any other Host.
  const url=new URL(env.P4_CASE_ASSISTANT_MCP_URL??`http://127.0.0.1:${port}/internal/mcp`);
  if(url.protocol!=='http:'||!LOOPBACK.includes(url.hostname)||url.pathname!=='/internal/mcp'||url.search||url.username)throw new Error('case_assistant_evidence_mcp_url_invalid');
  const ttl=Number(env.P4_CASE_ASSISTANT_EVIDENCE_GRANT_SECONDS??'600');
  if(!Number.isInteger(ttl)||ttl<60||ttl>900)throw new Error('case_assistant_evidence_grant_seconds_invalid');
  return {...common,publicKey,allowedHosts:[...new Set([...LOOPBACK,...allowedHosts])],
    mcp:{privateKey,issuer:documents.mcp.issuer,audience:documents.mcp.audience,url:url.href},grantTtlSeconds:ttl};
}

export function loadCaseAssistEvidenceWorkerConfig(env:NodeJS.ProcessEnv):CaseAssistEvidenceWorkerConfig|undefined {
  if(!flag(env))return;
  const common=shared(env),privateKey=pem(env.P4_CASE_ASSISTANT_A2A_PRIVATE_KEY,'PRIVATE');
  if(!common||!privateKey||!env.P4_CASE_ASSISTANT_A2A_URL)throw new Error('case_assistant_evidence_configuration_required');
  const url=new URL(env.P4_CASE_ASSISTANT_A2A_URL);
  if(!['http:','https:'].includes(url.protocol)||!url.pathname.endsWith('/internal/a2a')||url.search||url.username)throw new Error('case_assistant_evidence_a2a_url_invalid');
  const timeoutMs=Number(env.P4_CASE_ASSISTANT_A2A_TIMEOUT_MS??'8000');
  if(!Number.isInteger(timeoutMs)||timeoutMs<1000||timeoutMs>15000)throw new Error('case_assistant_evidence_timeout_invalid');
  return {...common,privateKey,url:url.href.replace(/\/$/,''),timeoutMs};
}
