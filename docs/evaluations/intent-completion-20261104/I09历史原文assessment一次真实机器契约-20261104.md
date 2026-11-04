# I09历史原文assessment一次真实机器契约

2026-11-04按已核脚本和27件绑定输入，使用现有RAG `SDKRuntime.complete(stage=assessment) → machine-runtime tools → _parse`，DeepSeek模型执行一次。没有检索、Embedding、SQL、部署或四阶段整链调用，没有重复stub或失败重试。

实际总耗时14.546秒。provider及runtime均HTTP200，唯一远端转发一次，工具名为`submit_rag_assessment`，参数符合现有assessment schema，finish_reason为tool_calls。真实返回relevant=true、sufficient=true、selected=[1]、rewrite为空、missing为空，现有_parse成功映射唯一历史文档ID。

独立核对输入只有已绑定历史业务比对表Sheet1完整A19:G19，保留币种相等时总额关系及币种不等时金额关系的另一分支。原问题询问同币种，证据相关且包含所问关系，selected=1有原文支持；这只是该历史原文的机器契约与相关性核查，不证明规则当前效力、现行公共库授权范围或来源检索能力，不代表公共RAG已恢复，也未生成最终业务答复。

服务原始usage为prompt_tokens=1,401（cached=0）、completion_tokens=424（reasoning=316、text=107）、total_tokens=1,825。推理是completion细分项，不能重复相加；细项与总项差1按原回执保留。实际租户费用未知。

owned runtime正常exit0，监督Job关闭，临时目录移除，两个随机本地端口释放；没有使用8097或主站端口。真实原件、请求、provider/runtime SSE、工具参数、用量及清理证据在私有目录：

`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/i09-assessment-once-01a1966c-v1/real-20261104-055250-c19573/`

result-manifest SHA256：`280c8c85fcbc85b6af4f3b2e1253fbc0a0a636ef8c7de9baa90b47856cd7881d`。独立复核另存该目录`independent-qa-review.private.json`，不覆盖原执行产物。
