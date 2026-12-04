import {loadDocumentCloudConfig} from '../packages/server/src/modules/documents/cloud-extraction-config.js';

try {
  const config=loadDocumentCloudConfig();
  if(!config) throw new Error('document_cloud_disabled');
  const url=new URL(config.cloud.endpoint);
  console.log(JSON.stringify({
    enabled:true, provider:config.cloud.policy.provider, model:config.cloud.model,
    endpointHost:url.hostname, endpointPath:url.pathname,
    nerHost:new URL(config.ner.baseUrl).hostname, sourceSpans:config.nerSourceSpans===true,
    hostedQwen:config.local.service.hostedQwen!==undefined,
    policyDataClass:config.cloud.policy.dataClass, policyPurpose:config.cloud.policy.purpose,
    pricingConfigured:config.cloud.pricing!==undefined,
  }));
} catch(error) {
  console.error(JSON.stringify({enabled:false,error:error instanceof Error?error.message:'configuration_error'}));
  process.exitCode=1;
}
