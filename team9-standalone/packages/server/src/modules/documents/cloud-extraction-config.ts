import { z } from 'zod';
import { isResponsesEndpoint } from '../../model/cloud-endpoint.js';
import { ASSISTANT_CAPACITY_DEFAULTS, ASSISTANT_CAPACITY_LIMITS, loadIntakeConfig, loadLocalIntakeConfig, type IntakeConfig } from '../intake/config.js';
import {DocumentCloudPricingSchema,type DocumentCloudPricing} from './cloud-cost.js';

export const DocumentEgressPolicySchema = z.strictObject({
  id:z.string().min(1).max(100),version:z.string().min(1).max(100),approvalRef:z.string().min(1).max(200),
  dataClass:z.literal('public_synthetic'),purpose:z.literal('document_extraction'),provider:z.enum(['azure-openai','bailian']),
  deployment:z.string().min(1).max(100),actualModels:z.array(z.string().min(1).max(100)).min(1),
  endpoint:z.string().url().refine(isResponsesEndpoint),
  region:z.string().min(1).max(100),retention:z.string().min(1).max(300),trainingUse:z.literal('disabled'),
  subprocessors:z.array(z.string().min(1).max(100)).min(1),expiresAt:z.iso.datetime(),
  caseIds:z.array(z.uuid()).min(1).max(100),documentIds:z.array(z.uuid()).min(1).max(2000),
});
export type DocumentEgressPolicy = z.infer<typeof DocumentEgressPolicySchema>;
export const DocumentV2OutputConfigSchema=z.strictObject({reasoningEffort:z.literal('low'),maxOutputTokens:z.literal(32768)});
export interface DocumentCloudConfig {
  caseAuthorization?:boolean;
  /** Automatically apply the shared public/synthetic policy in this Demo environment. */
  policyReuse?:boolean;
  cloud: Omit<NonNullable<IntakeConfig['cloud']>,'policy'> & {policy:DocumentEgressPolicy;reasoningEffort?:'low';pricing?:DocumentCloudPricing};
  local: NonNullable<IntakeConfig['local']>;
  ner: NonNullable<IntakeConfig['ner']>;
  maxSourceBytes:number;
  maxPrivacyCalls:number;
  nerSourceSpans?:boolean;
  /** Opt-in only. V1 keeps the base cloud settings and request shape. */
  v2Output?:z.infer<typeof DocumentV2OutputConfigSchema>;
}
export function documentCloudExecutionConfig(config:DocumentCloudConfig,v2:boolean):DocumentCloudConfig {
  const {reasoningEffort:_ignored,...base}=config.cloud;
  if(!Number.isSafeInteger(base.maxOutputTokens)||base.maxOutputTokens<1||base.maxOutputTokens>16384)throw new Error('document_cloud_output_capacity_invalid');
  const output=v2&&config.v2Output?DocumentV2OutputConfigSchema.parse(config.v2Output):undefined;
  return {...config,cloud:{...base,...(output?{maxOutputTokens:output.maxOutputTokens,reasoningEffort:output.reasoningEffort}:{})}};
}
/** Separate purpose and document allowlist; intake approval never enables document egress. */
export function loadDocumentCloudConfig(env:NodeJS.ProcessEnv=process.env):DocumentCloudConfig|undefined {
  if(env.P3_DOCUMENT_CLOUD_ENABLED===undefined||env.P3_DOCUMENT_CLOUD_ENABLED==='false')return undefined;
  if(env.P3_DOCUMENT_CLOUD_ENABLED!=='true')throw new Error('document_cloud_flag_invalid');
  if(env.P3_CLOUD_MODE!=='public_synthetic')throw new Error('document_cloud_dependencies_required');
  let provider:'azure-openai'|'bailian';
  try{provider=z.enum(['azure-openai','bailian']).parse(env.P3_DOCUMENT_CLOUD_PROVIDER??'azure-openai');}
  catch{throw new Error('document_cloud_provider_invalid');}
  const base=provider==='azure-openai'?loadIntakeConfig(env):undefined;
  const local=provider==='bailian'?loadLocalIntakeConfig(env,true):base?.local;
  const nerUrl=env.P1_NER_BASE_URL,nerToken=env.P1_NER_TOKEN;
  if(!local||!nerUrl||!nerToken||provider==='azure-openai'&&!base?.cloud)throw new Error('document_cloud_dependencies_required');
  const positive=(key:string,fallback:number,max:number)=>{
    const value=env[key]===undefined?fallback:Number(env[key]);
    if(!Number.isSafeInteger(value)||value<1||value>max)throw new Error(`document_cloud_budget_invalid:${key}`);
    return value;
  };
  const requiredPositive=(key:string,max:number)=>{
    if(env[key]===undefined)throw new Error(`missing_configuration:${key}`);
    return positive(key,1,max);
  };
  const required=(key:string)=>{if(!env[key])throw new Error(`missing_configuration:${key}`);return env[key]!;};
  let cloudBase:Omit<DocumentCloudConfig['cloud'],'policy'|'reasoningEffort'|'pricing'>;
  if(provider==='azure-openai'){
    const {policy:_basePolicy,...azureCloud}=base!.cloud!;
    cloudBase=azureCloud;
  }
  else {
    if(!local.service.hostedQwen||local.service.hostedQwen.model!==local.model)throw new Error('document_cloud_provider_policy_mismatch');
    const endpoint=`${local.service.baseUrl.replace(/\/$/,'')}/responses`;
    cloudBase={token:local.service.token,endpoint,model:local.model,timeoutMs:positive('P3_DOCUMENT_CLOUD_TIMEOUT_MS',120_000,240_000),
      maxInputTokens:positive('P3_DOCUMENT_CLOUD_MAX_INPUT_TOKENS',ASSISTANT_CAPACITY_LIMITS.maxCloudInputBytes,ASSISTANT_CAPACITY_LIMITS.maxCloudInputBytes),
      maxOutputTokens:positive('P3_DOCUMENT_CLOUD_MAX_OUTPUT_TOKENS',16_384,16_384),
      requestsPerMinute:positive('P3_DOCUMENT_CLOUD_REQUESTS_PER_MINUTE',1,100_000),
      dailyBudgetMicros:requiredPositive('P3_DOCUMENT_CLOUD_DAILY_BUDGET_MICROS',Number.MAX_SAFE_INTEGER),
      callBudgetMicros:requiredPositive('P3_DOCUMENT_CLOUD_CALL_BUDGET_MICROS',Number.MAX_SAFE_INTEGER),
      inputMicrosPerMillion:requiredPositive('P3_DOCUMENT_CLOUD_INPUT_MICROS_PER_MILLION',Number.MAX_SAFE_INTEGER),
      outputMicrosPerMillion:requiredPositive('P3_DOCUMENT_CLOUD_OUTPUT_MICROS_PER_MILLION',Number.MAX_SAFE_INTEGER),
    };
  }
  let policy:DocumentEgressPolicy;
  try{policy=DocumentEgressPolicySchema.parse(JSON.parse(env.P3_DOCUMENT_EGRESS_POLICY_JSON??''));}
  catch{throw new Error('document_cloud_policy_invalid');}
  if(Date.parse(policy.expiresAt)<=Date.now()||policy.provider!==provider||policy.endpoint!==cloudBase.endpoint||policy.deployment!==cloudBase.model)throw new Error('document_cloud_policy_mismatch');
  if(provider==='bailian'&&!policy.actualModels.includes(cloudBase.model))throw new Error('document_cloud_provider_policy_mismatch');
  const cloud={...cloudBase,policy};
  const maxOutputTokens=provider==='azure-openai'&&env.P3_DOCUMENT_CLOUD_MAX_OUTPUT_TOKENS===undefined?cloud.maxOutputTokens:Number(env.P3_DOCUMENT_CLOUD_MAX_OUTPUT_TOKENS??cloud.maxOutputTokens);
  if(!Number.isSafeInteger(maxOutputTokens)||maxOutputTokens<1||maxOutputTokens>16384)throw new Error('document_cloud_output_capacity_invalid');
  const timeoutMs=env.P3_DOCUMENT_CLOUD_TIMEOUT_MS===undefined?cloud.timeoutMs:Number(env.P3_DOCUMENT_CLOUD_TIMEOUT_MS);
  if(!Number.isSafeInteger(timeoutMs)||timeoutMs<1||timeoutMs>240000)throw new Error('document_cloud_timeout_invalid');
  const nerSourceSpans=env.P3_DOCUMENT_NER_SOURCE_SPANS_ENABLED;
  const caseAuthorization=env.P3_DOCUMENT_CASE_AUTHORIZATION_ENABLED;
  const policyReuse=env.P3_DOCUMENT_POLICY_REUSE_ENABLED;
  if(policyReuse!==undefined&&!['true','false'].includes(policyReuse))throw new Error('document_policy_reuse_flag_invalid');
  if(caseAuthorization!==undefined&&!['true','false'].includes(caseAuthorization))throw new Error('document_case_authorization_flag_invalid');
  if(nerSourceSpans!==undefined&&!['true','false'].includes(nerSourceSpans))throw new Error('document_ner_spans_flag_invalid');
  const effort=env.P3_DOCUMENT_CLOUD_V2_REASONING_EFFORT,outputTokens=env.P3_DOCUMENT_CLOUD_V2_MAX_OUTPUT_TOKENS;
  const v2Output=effort===undefined&&outputTokens===undefined?undefined:
    DocumentV2OutputConfigSchema.safeParse({reasoningEffort:effort,maxOutputTokens:Number(outputTokens)});
  if(v2Output&&!v2Output.success)throw new Error('document_cloud_v2_output_invalid');
  let pricing:DocumentCloudPricing|undefined;
  if(env.P3_DOCUMENT_CLOUD_PRICING_JSON!==undefined){
    if(provider!=='azure-openai')throw new Error('document_cloud_pricing_provider_mismatch');
    try{pricing=DocumentCloudPricingSchema.parse(JSON.parse(env.P3_DOCUMENT_CLOUD_PRICING_JSON));}
    catch{throw new Error('document_cloud_pricing_invalid');}
    if(pricing.deployment!==policy.deployment||policy.actualModels.some(model=>!pricing!.actualModels.includes(model as DocumentCloudPricing['actualModels'][number])))throw new Error('document_cloud_pricing_mismatch');
  }
  const maxSourceBytes=positive('P3_ASSISTANT_MAX_SOURCE_BYTES',ASSISTANT_CAPACITY_DEFAULTS.maxSourceBytes,ASSISTANT_CAPACITY_LIMITS.maxSourceBytes);
  const maxPrivacyCalls=positive('P3_ASSISTANT_MAX_PRIVACY_CALLS',ASSISTANT_CAPACITY_DEFAULTS.maxPrivacyCalls,ASSISTANT_CAPACITY_LIMITS.maxPrivacyCalls);
  return {cloud:{...cloud,policy,maxOutputTokens,timeoutMs,...(pricing?{pricing}:{})},local,ner:{baseUrl:nerUrl,token:nerToken,allowHttp:env.P1_NER_ALLOW_HTTP==='true',timeoutMs:60_000},
    ...(caseAuthorization==='true'?{caseAuthorization:true}:{}),
    ...(policyReuse==='true'?{policyReuse:true}:{}),
    ...(nerSourceSpans==='true'?{nerSourceSpans:true}:{}),
    ...(v2Output?.success?{v2Output:v2Output.data}:{}),
    maxSourceBytes,maxPrivacyCalls};
}
