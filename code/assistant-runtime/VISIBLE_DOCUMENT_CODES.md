# 本批可见材料的单份传输合同

P0 R24S07 的旧请求同时传 visible documents 与 authorized_evidence.documents，7 份原文重复传输，超过既有 4,000,000 UTF-8 字节上限。此修复只消除重复正文，不调整请求上限、授权或检索权限。

新 business_payload：

```json
{
  "task_id": 1,
  "task_version": "本轮真实版本",
  "document_index": [{"doc_code": "DOC-A", "doc_id": 1, "type_code": "DD"}],
  "visible_document_codes": ["DOC-A"],
  "authorized_evidence": {"documents": [{"doc_code": "DOC-A", "sources": []}]},
  "items": [{"id": "规则实例ID"}]
}
```

- 完整原文只放 authorized_evidence.documents 一次，新合同不再传 payload.documents。runtime 的 visibleBusinessPayload 在内存按代码顺序取回授权原件，不复制、删改正文，不用目录摘要替代原件。
- `visible_document_codes: []` 就是不在首条提示内联材料。document_index 保持存在，read_authorized_evidence 的 query 和旧 offset 路径仍可访问整单获授权材料；本批可见列表不是证据工具授权范围。
- 未知/非字符串/重复代码，缺授权文档集，文档身份缺失或歧义，以及新列表与旧 documents 混用均拒绝。沿现有 parseRun→handleRun 错误路径返回 422，不把未知代码当空列表或全单。
- 没有 visible_document_codes 的旧 payload.documents（含旧侧载方式）保持兼容。task_id/task_version、完整输入哈希、字段/规则内容、外部引用 trace 和 RAG/法宝自主调用权限保持。

生产修改只在 src/business-evidence.ts，直接验证在 src/visible-document-codes.test.ts。旧 runtime 不理解新列表，须在唯一 QA 安全点与 Python 发送方一起更新，不能先让旧进程消费新合同；本会话不重载服务。

离线测试用实际函数片段执行 parseRun、readLimitedBody 和 read_authorized_evidence，不启动 HTTP/SDK 服务。纯合成用例可直接加入既有断网测试；实际 R24S07 快照只从私有路径读取，按当前 Python 适配器指令构造同协议 HTTP body，只记录 UTF-8 字节数/哈希，不提交原文。真实执行和统一重载由 QA 负责。

## 本轮验证与冻结证据

R24S07 私有保存请求含 7 份授权单据。以当前适配器原样指令、本次 32 位请求标识和现有 envelope 构造 body；本地 Python HTTPX 0.28.1 `Request.content` 与 Bun UTF-8 字节数一致，没有发送请求：

| 请求形式 | 实际 UTF-8 字节数 | 原 4,000,000 字节上限 |
| --- | ---: | --- |
| 旧 visible documents + authorized_evidence 双份正文 | 5,831,558 | 超出 |
| 一份授权正文 + 全 7 个可见代码 | 2,977,387 | 以内 |
| 一份授权正文 + 空可见代码（空依赖） | 2,977,231 | 以内 |

实际 readLimitedBody 函数拒绝旧大请求、接纳新请求；parseRun 通过新合同并保留全单工具索引；空可见输入仍含 7 份材料的 document_index。另验证 UTF-8 恰好 4,000,000 字节接纳、4,000,001 字节拒绝。单份授权材料本身未来超过上限仍会被现有合同拒绝，本轮没有实现上传流协议或绕开上限。

定向离线 **25/25 通过**，含本轮 8 项合成合同/工具/边界测试、1 项真实保存材料的离线体积与解析、16 项既有证据/提示/外部引用/模型配置回归；外连/服务/子进程保护触发 0 次。`tsc --noEmit` 通过。首轮 1 项用例误把已有去重视图包装层当直接 documents；按现有 input/evidence_sources 结构修正断言，未改生产实现迁就测试。

私有证据目录：`C:/Users/28462/.codex/visualizations/2026/11/02/01a19c41-2f40-74d2-bc5c-d5cead0c4110/visible-document-codes-20261103/`。仅记录本轮 baseline、最终 SHA256、净补丁、测试/类型日志和不含原文的 `real-request-byte-receipt.json`；源材料及适配器指令留在私有路径。冻结清单见该目录 `after.json`。

运行测试（`code/assistant-runtime`）时，先将 HBCN_R24_PRIVATE_REQUEST、HBCN_R24_SIZING_CONTEXT、HBCN_R24_SIZE_RECEIPT 指向上述私有输入/体积上下文/输出路径；不设置这些变量时只运行合成测试，不冒充真实材料体积验证。

```powershell
& 'C:/Users/28462/AppData/Local/Programs/Bun/bun.exe' test --no-env-file --preload ../../docs/integration/evidence/external-citation-receipts-20261103/offline-preload.ts ./src/visible-document-codes.test.ts ./src/business-evidence.test.ts ./src/business-mode.test.ts ./src/external-receipts.test.ts ./src/model-config.test.ts
node node_modules/typescript/bin/tsc --noEmit
```

本轮不改 Python、PG、前端或权限配置，不启动/重启服务，不调用真实模型/OCR/RAG/SDK，不提交推送部署。TS 合同离线通过不等于目标服务已修复：由业务负责人接入发送方，再由唯一 QA 在安全点统一加载同版代码，验证 R24S07 不再在模型调用前因重复正文而 413。
