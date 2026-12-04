/** What was seen when processing stopped, as recorded by the service (a fixed code, never a provider's message). */
const reasons:Record<string,string>={
  azure_transport_not_connected:'未能连上云端识别服务（网络或域名解析失败）',
  azure_transport_reset:'与云端识别服务的连接中途断开',
  azure_transport_tls:'与云端识别服务的安全连接未能建立（证书或代理问题）',
  azure_transport_timeout:'云端识别服务长时间没有响应',
  azure_transport_redirect:'云端识别服务地址返回了跳转，未得到识别结果',
  azure_transport_invalid_request:'识别请求的连接配置无效，请求未能发出',
  azure_transport_error:'与云端识别服务的连接失败',
  azure_http_5xx:'云端识别服务内部出错',
  azure_http_unexpected:'云端识别服务返回了非预期的状态',
  azure_response_unreadable:'云端识别服务的回复无法读取',
  azure_response_not_completed:'云端识别服务未完成本次请求',
  azure_stream_protocol:'云端识别服务的回复不完整',
  gateway_timeout:'识别请求超过处理时限',
  qwen_timeout:'材料识别服务未在时限内完成',
  qwen_truncated:'材料识别结果超过长度上限',
  qwen_transport_error:'未能连上材料识别服务',
  qwen_unavailable:'材料识别服务暂不可用',
  local_output_source:'隐私保护识别结果与原文不一致，未通过校验',
  local_output_source_ambiguous:'隐私保护识别结果在原文中无法唯一定位',
  privacy_ner_unavailable:'隐私保护检查服务暂不可用',
};
export function processingFailureReason(diagnostic?:string){return diagnostic?reasons[diagnostic]:undefined;}

export function processingFailureText(code?:string,diagnostic?:string){
  if(diagnostic==='azure_rate_limited')return '识别服务限制了请求频率，本次解析未完成。';
  if(diagnostic==='document_dictionary_references')return '字段配置中的编号未通过校验，材料解析已停止。';
  if(diagnostic==='privacy_mask_mapping')return '材料隐私保护校验未完成，解析已停止。';
  const messages:Record<string,string>={
    daily_budget_exhausted:'今日处理额度不足，本次解析未完成。',
    request_budget_exhausted:'本次处理超过单次额度，需要检查处理配置。',
    input_budget_exhausted:'本次待处理内容超过限制，需要检查材料处理配置。',
    call_budget_exhausted:'本次解析已达到调用次数上限，需要检查失败原因。',
    budget_exhausted:'处理额度受限，需要先核对具体限制。',
    rate_limited:'请求频率受限，本轮自动重试已结束。',
    qwen_busy:'材料识别服务繁忙，本轮等待已结束。',
    ocr_busy:'文字识别服务繁忙，本轮等待已结束。',
    invalid_output:'识别结果未通过校验，材料解析未完成。',
    document_processing_failed:'材料处理未完成，需要检查失败原因。',
    execution_unknown:'上次解析未完成，现有处理记录需要核查。',
  };
  return messages[code??'']??'材料解析未完成，请检查失败原因后再处理。';
}
