import test from 'node:test';
import assert from 'node:assert/strict';
import {loadDocumentCloudConfig} from '../packages/server/src/modules/documents/cloud-extraction-config.js';

const base='https://fixture.cn-beijing.maas.aliyuncs.com/compatible-mode/v1';
const policy=JSON.stringify({id:'fixture-doc',version:'fixture-v1',approvalRef:'fixture-only',dataClass:'public_synthetic',purpose:'document_extraction',provider:'bailian',deployment:'qwen3.8-flash',actualModels:['qwen3.8-flash'],endpoint:`${base}/responses`,region:'fixture',retention:'fixture',trainingUse:'disabled',subprocessors:['fixture'],expiresAt:'2099-01-01T00:00:00.000Z',caseIds:['00000000-0000-4000-8000-000000000001'],documentIds:['00000000-0000-4000-8000-000000000002']});

function fixtureEnv():NodeJS.ProcessEnv {
  return {P2_DOCUMENT_ENABLED:'true',P2_READER_ENABLED:'true',P3_CLOUD_MODE:'public_synthetic',P3_DOCUMENT_CLOUD_ENABLED:'true',P3_DOCUMENT_CLOUD_PROVIDER:'bailian',P3_LOCAL_INTAKE_ENABLED:'true',P3_LOCAL_INTAKE_VALIDATED:'true',P1_QWEN_PROVIDER:'bailian',P1_QWEN_BASE_URL:base,P1_QWEN_TOKEN:'fixture-token',P1_QWEN_MODEL:'qwen3.8-flash',P1_QWEN_HOSTED_POLICY_JSON:JSON.stringify({version:'bailian-hosted-v1',approvalRef:'fixture-only',dataClass:'authorized_original',model:'qwen3.8-flash',baseUrl:base,expiresAt:'2099-01-01T00:00:00.000Z'}),P3_ASSISTANT_LOCAL_TIMEOUT_MS:'120000',P3_ASSISTANT_LOCAL_MAX_INPUT_TOKENS:'6000',P3_ASSISTANT_LOCAL_MAX_OUTPUT_TOKENS:'2048',P3_ASSISTANT_LOCAL_REQUESTS_PER_MINUTE:'12',P3_ASSISTANT_LOCAL_DAILY_BUDGET_MICROS:'100',P3_ASSISTANT_LOCAL_CALL_BUDGET_MICROS:'100',P3_ASSISTANT_LOCAL_INPUT_MICROS_PER_MILLION:'100',P3_ASSISTANT_LOCAL_OUTPUT_MICROS_PER_MILLION:'100',P3_DOCUMENT_CLOUD_MAX_INPUT_TOKENS:'524288',P3_DOCUMENT_CLOUD_MAX_OUTPUT_TOKENS:'16384',P3_DOCUMENT_CLOUD_TIMEOUT_MS:'120000',P3_DOCUMENT_CLOUD_REQUESTS_PER_MINUTE:'1',P3_DOCUMENT_CLOUD_DAILY_BUDGET_MICROS:'100',P3_DOCUMENT_CLOUD_CALL_BUDGET_MICROS:'100',P3_DOCUMENT_CLOUD_INPUT_MICROS_PER_MILLION:'100',P3_DOCUMENT_CLOUD_OUTPUT_MICROS_PER_MILLION:'100',P3_ASSISTANT_MAX_SOURCE_BYTES:'120000',P3_ASSISTANT_MAX_PRIVACY_CALLS:'64',P1_NER_BASE_URL:'http://127.0.0.1:18543',P1_NER_TOKEN:'fixture-token',P1_NER_ALLOW_HTTP:'true',P3_DOCUMENT_NER_SOURCE_SPANS_ENABLED:'true',P3_DOCUMENT_EGRESS_POLICY_JSON:policy};
}

test('bailian document provider preserves explicit hosted identity',()=>{
  const config=loadDocumentCloudConfig(fixtureEnv());
  assert.equal(config?.cloud.policy.provider,'bailian');
  assert.equal(config?.cloud.endpoint,`${base}/responses`);
  assert.equal(config?.cloud.model,'qwen3.8-flash');
  assert.equal(config?.cloud.pricing,undefined);
  assert.equal(config?.local.service.hostedQwen?.model,'qwen3.8-flash');
});

test('document provider cannot be validated before local capability flag',()=>{
  const env=fixtureEnv(); env.P3_LOCAL_INTAKE_VALIDATED='false';
  assert.throws(()=>loadDocumentCloudConfig(env),/local_intake_capability_validation_required/);
});
