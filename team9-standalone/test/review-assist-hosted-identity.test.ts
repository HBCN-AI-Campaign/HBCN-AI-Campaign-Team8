import test from 'node:test';
import assert from 'node:assert/strict';
import {loadReviewAssistConfig,reviewAssistIdentity} from '../packages/server/src/modules/review-delivery/model.ts';
const base='https://synthetic.cn-beijing.maas.aliyuncs.com/compatible-mode/v1';
const policy={version:'bailian-hosted-v1',approvalRef:'sample-only',dataClass:'authorized_original',model:'qwen3.8-flash',baseUrl:base,expiresAt:null};
const env={P3_REVIEW_ASSIST_ENABLED:'true',P1_QWEN_BASE_URL:base,P1_QWEN_TOKEN:'synthetic-secret',P1_QWEN_MODEL:'qwen3.8-flash',P1_QWEN_PROVIDER:'bailian',P1_QWEN_HOSTED_POLICY_JSON:JSON.stringify(policy)};
test('hosted identity binds policy but never calls it a weight revision',()=>{
 const a=loadReviewAssistConfig(env)!; assert.equal(a.hostedIdentity?.weightRevision,'not_provided');assert.equal(a.modelRevision,undefined);
 assert.notEqual(a.hostedIdentity?.fingerprint,loadReviewAssistConfig({...env,P1_QWEN_HOSTED_POLICY_JSON:JSON.stringify({...policy,approvalRef:'other'})})!.hostedIdentity?.fingerprint);
 assert.equal(a.hostedIdentity?.fingerprint,loadReviewAssistConfig({...env,P1_QWEN_TOKEN:'different-secret'})!.hostedIdentity?.fingerprint);
 assert.throws(()=>loadReviewAssistConfig({...env,P1_QWEN_HOSTED_POLICY_JSON:JSON.stringify({...policy,model:'other'})}));
});
test('local provider retains its existing explicit revision requirement and identity',()=>{
 const local={...env,P1_QWEN_PROVIDER:'local-vllm',P1_QWEN_MODEL:'Qwen/Qwen3.5-9B',P1_QWEN_HOSTED_POLICY_JSON:''};
 assert.throws(()=>loadReviewAssistConfig(local));const revision='a'.repeat(40);
 assert.equal(reviewAssistIdentity(loadReviewAssistConfig({...local,P3_REVIEW_ASSIST_MODEL_REVISION:revision})!),revision);
});
