# I09：DeepSeek 与已有 machine-runtime 只读核查

2026-11-04。本轮只读代码、既有验收记录、资源指南和官方文档；仅新增本记录。没有启动或实例化服务，没有业务 HTTP、模型、Embedding、SQL、安装、测试、构建、配置变更或云端操作。此前已验收的留源修复未改动。

## 结论

已有适配器可继续复用，未锁死 Qwen；但不能沿用历史 Qwen 的 `json_schema` 成功结论。百炼当前 DeepSeek 页面明确列出 `deepseek-v4.1-flash` 支持 JSON Object、不支持 JSON Schema。现实现默认发送 `response_format.type=json_schema` 且 `strict=true`，因此该默认机制与公开支持范围不符。已有 `tools` 分支是最小候选接缝，其在汇丰实际端点上的指定工具调用与返回格式仍未验收。没有依据要求另造 runtime、Agent 或框架，也没有依据宣布当前公共 RAG 故障已修复。

## 实现与官方依据

| 项目 | 只读发现与边界 |
|---|---|
| 模型配置 | `machine-runtime/src/server.ts` 从 `AI_MODEL` 读取；`src/runner.ts` 将 `config.model` 注册到 `hsbc-bailian` 提供器，没有 Qwen 专用判断。 |
| 原生机制 | `runner.ts` 发送固定阶段 Schema 的 `json_schema/strict=true`，移除工具；只接受一次请求、唯一合法 JSON 和自然成功终态。JSON Object 不是这个机制；现代码没有第三种 `json_object` 模式，不应静默降级。 |
| 既有工具机制 | 只暴露该阶段结果工具，固定 `tool_choice` 为该函数、`parallel_tool_calls=false`；禁用 SDK 重试与第二次模型请求；原始参数 JSON 和执行值均校验且须一致。它没有显式设置供应商 `function.strict=true`，不能称为供应商保证的严格生成；应用侧 Ajv/Python 严格校验仍保留。 |
| SDK | 锁文件和已安装包均有 `@opencode/sdk@2.0.32`、`@opencode/plugin@2.0.32`、`ajv@8.17.1`。现有 SDK、core、AI 包和 `dist/providers/openai-compatible.js` 存在，插件声明含 `http.request/http.response`。官方 V2 文档支持嵌入式 `OpenCode.create`、插件 transform 和原生 HTTP hook，足以支持当前适配思路；文档不是本次启动成功证据。 |
| 平台依赖 | 本机 `@lydell/node-pty-win32-x64` 存在；Linux 的 `@opencode-ai/pty-linux-x64-gnu` 本机未见。README 已记录目标 Linux 曾缺此包，需完整 WASM 资产及目标平台依赖，不能把 Windows node_modules 复制到 Linux。当前终端 PATH 未解析到 bun；未进一步查找或启动，不能据此认定其他受控环境没有 Bun。 |
| 四阶段 | `app/runtime_schemas.py` 现有 QueryPlan / Assessment / AnswerDraft / Verification，以及固定 `schemas.json`，继续复用。未重新导出或运行校验命令。 |

官方来源（2026-11-04 读取）：

- [百炼 DeepSeek](https://help.aliyun.com/zh/model-studio/deepseek-api)：目标型号 JSON Object / JSON Schema 支持范围；功能表列 Function Calling，但这不等于汇丰代理端点已支持所有参数。
- [百炼结构化输出](https://help.aliyun.com/zh/model-studio/qwen-structured-output)：JSON Object 保障可解析 JSON，不保证固定键名和类型；JSON Schema 是另一机制。
- [百炼 Function Calling](https://help.aliyun.com/zh/model-studio/qwen-function-calling)：指定函数的 `tool_choice` 和并行控制用法；页面明确这些用法只适用于支持相应参数的模型。其支持列表出现 `deepseek-v4.1-flash-1017`，不能擅自把团队授权型号换成该快照。
- [OpenCode V2 SDK](https://opencode.ai/v2/docs/build/sdk)、[V2 插件服务端](https://opencode.ai/v2/docs/build/plugins/server/)：与现实现所用嵌入式 SDK 和钩子对应；本轮另以已安装 2.0.32 包声明核对接口存在。

共享《02_云资源与AI_API使用指南.docx》列 DeepSeek 复杂推理/Agent 与联网搜索及 OpenAI 调用示例；未找到指定工具强制调用或原生 JSON Schema 的契约验收。成本速查记录 HTTP 200 和结构化抽取表现，也未证明本 machine-runtime 的 DeepSeek 输出机制。授权继续以 AGENTS 和指南为准，不转用 Qwen 普通文本或其他模型。

## 历史实证与接线

`code/rag-service/docs/acceptance/2026-10-23-machine-runtime.json` 明确模型为 `qwen3.8-flash`：工具模式真实运行失败，曾出现多余右花括号；原生 Schema 两题七阶段通过结构校验，其中一题完成四阶段与引用，另一题依据不足停止。不能把离线模拟、临时 Linux 合成链路或该 Qwen 结果标成当前 DeepSeek 通过。

`2026-10-24-runtime-consumer.json` 是协议 2 的消费者单次验证，readyz 无 machine_protocol，范围明确排除完整 Agentic 图和浏览器，不能补作 DeepSeek 四阶段机器契约证据。对本次检查的 machine-runtime、RAG 验收目录及助手记录做定向检索，未找到 DeepSeek + 本适配器结构化阶段成功记录；结论为“尚未验收”，不是“不可能支持”。

Python 已有 `SDKRuntime.complete` 接收 `stage`：structured 时发送 `/rag/runs`，附 machine_protocol=1、阶段和 Schema 摘要；返回须为 `rag_result`，摘要/阶段匹配、model_requests=1，随后严格 Python 模型校验。`health()` 检查 readyz 协议及四摘要，但不验证真实模型能力。

后续接入只需现有配置：RAG 一侧 `RAG_RUNTIME_MODE=structured`、已有机器适配地址与匹配凭证；机器侧获准的 `AI_BASE_URL/AI_API_KEY/AI_MODEL=deepseek-v4.1-flash`、显式 `RAG_MACHINE_OUTPUT_MODE=tools`、机器服务凭证。不能仅改模型名就把当前 legacy 主助手地址当成机器服务。README 的兼容值 `RAG_RUNTIME_MODE=text` 与现 `config.py` 不符，代码合法兼容值为 `legacy`；本轮未修改文档或配置。

前轮实际部署证据是公共 RAG 有效 legacy → 18311 主助手 → DeepSeek，尚无机器适配上线证据。本轮未重查远端。既有本地留源修复仅保护后续解析失败；原先公共 query 的 invalid_assessment、零来源结果仍失败，实际原始输出不可得。

## 根会话可安排的最小真实原文验证

只安排一次已有 `assessment` 阶段调用，不跑完整图、重检索、Embedding 或自动补救。前提是根会话已准备并授权运行现有适配器及 `tools` 配置；本轮没有准备进程或改配置。

1. 输入使用历史公共 KB 已知原件 `e1433f17-d1e2-4089-bfc1-9ffe9c050e8f` 的原文证据，定位 `Sheet1!A19/G19`；读取完整相关条目并保留条件/例外，不把预期答案写进问题或 instructions。历史原件 SHA 为 `69787e4511feeaad3ae5c3ca879f85f02369e8a777da58ff946068c0457ed8bb`。该版本与当前共享近名文件不同，只能验证该历史原文的处理，不能认定其现时业务效力。没有现成 chunk_id 时留空，不编造召回记录、chunk 或页码。
2. 问题沿用“同一币种下，支付指令的加总金额与提款金额应满足什么关系？请依据共享业务资料说明并引用来源。”原文作为 evidence，保留文档标识、版本/历史状态、真实单元格定位和内容摘要；使用现有 `runtime_payload` 产生临时证据编号，不混用公开 doc ID 与模型序号。单一完整条目超过预算则本次不静默截断或擅自增加调用。
3. 经既有 `SDKRuntime.complete(message=问题, instructions=evidence_assessment.INSTRUCTIONS, evidence=原文列表, conversation=[], stage="assessment")` → `/rag/runs` → 既有 MachineRunner；用现有 `Assessment` 及 `_parse` 完成结构和编号校验。不要直接调用 `assess_context` 作为“一次”的保证，其可能追加联合检查。此处仅给接缝，没有实例化或执行。
4. 成功须同时满足协议/阶段/摘要正确、一次 provider 请求、唯一 `submit_rag_assessment` 参数且与执行值一致、Ajv/Python 和编号有效，以及实际选中的原文支持问题。记录安全诊断、耗时和可得的实际 usage；现有诊断未提供 token 用量时写未知，不能按一次 HTTP 虚构费用。失败保留原错误分类并停止，不改 JSON、换模型、自动回退或重复付费调用。

即便这一步成功，也仅证明 DeepSeek 在指定端点处理该真实原文的 assessment 接缝，不证明四阶段、现时规则效力、当前公共召回或网站来源链通过。根会话另行决定部署和公共链路验收。
