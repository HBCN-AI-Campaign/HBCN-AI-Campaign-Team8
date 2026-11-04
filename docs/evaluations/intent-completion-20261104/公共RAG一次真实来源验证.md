# 公共 RAG 一次真实来源验证（2026-11-04）

一次真实请求已执行完毕：**HTTP与契约/生产helper链路成功，但来源验证未通过**。原响应和helper均返回0来源，不能据此确认共享原件/片段/页码/原文支持关系，亦不能确认现行规则正确。

调用当前 `code/backend/app/assistant_knowledge.py:47` 的 `query_business_knowledge`，源SHA256 `6ada3df1441a387af243ac25e440aae86ed5210b4c3b3ec7ceef367e07469041`，前后未变。原受控backend.env提供公共18321地址及token；token仅内存使用，不落盘。实际唯一外层POST为 `http://127.0.0.1:18321/api/v1/retrievals`，问题按根指令原样发送，scope=business_rules/top_k=3/sources=[knowledge_base]/purpose=reference，300秒期限，无个人namespace、答案/预期关系/来源ID。未请求answers或完整答案生成入口，未重试、换库、上传、重建、改质量状态。

约14.516秒返回HTTP200，JSON契约1.3.3，服务自报0.5.3。响应：evidence_status=insufficient，stop_reason=invalid_assessment，source_status.knowledge_base=ok，rerank_status=disabled，retrieval_rounds=1，context_coverage.input_complete=false/selection_checked=false/source_documents=[]。实际警告含“证据判断格式异常，本次未确认依据充分”和“本轮验证未完成，未生成业务或法律结论”；query_context还将两个field值保留为ambiguous。原始正文已私存，helper保留不足和上下文警告，未跳过契约/quality或伪造来源。

本次返回的0来源没有document/chunk/page/content/quality元数据；不能推断是质量过滤导致，也不能推断库为空、目标文档缺失或资源缺失。评分只依据D既交历史记录中的旧原件绑定与Sheet1!G19，QA绑定独立保存且未进入请求。近似新版hash不同，此验证不替代当前规则版本适用性验收。

接口没有返回provider级模型/Embedding trace、token或费用。retrieval_rounds=1不能当作模型/Embedding调用次数。内部必要查询规划、评估、Embedding可能有实际用量，次数/token/费用均标未知，**不是零模型/零费用**；未为查账额外请求。

私有证据：`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/qa-01a1a0f4/public-rag-source-once-20261104-v1/`。含真实request、raw响应字节/JSON、HTTP头、生产helper返回、execution/source-validation和文件hash清单。请求进程已退出；无新runtime/服务/数据库进程，不触15432、主站或业务写入。后续同版字段真实验收待根安排。
