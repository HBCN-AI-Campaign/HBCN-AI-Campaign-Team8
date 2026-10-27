# RAG 专用结构化模型适配

候选实现，尚未常驻部署。它只供 RAG 的四个机器阶段使用，和主站面向人的助手 runtime 分别配置。外层 AI 继续调用 RAG HTTP API，无须导入内部代码。

```mermaid
flowchart LR
  G[RAG LangGraph] -->|stage + schema摘要 + 授权原文| M[本适配 HTTP /rag/runs]
  M --> SDK[OpenCode SDK 2.0.32]
  SDK --> MODE{显式输出机制}
  MODE -->|json_schema优先| N[原生response_format<br/>严格固定Schema / 不暴露工具]
  MODE -->|tools备选| T[指定唯一结果工具<br/>原始参数与执行值一致]
  N --> L[汇丰授权模型API<br/>一次模型HTTP请求]
  T --> L
  L --> V[原始JSON + Ajv严格校验]
  V -->|专用终态| P[Python严格模型<br/>编号 / 短引 / 原文状态 / 业务条件]
```

SDK负责会话、模型流和中断；本目录只适配RAG阶段契约。`RAG_MACHINE_OUTPUT_MODE=json_schema`为首选，通过公开HTTP钩子传递固定`response_format/json_schema/strict=true`；不暴露工具，唯一文本JSON、自然成功、一次HTTP才可接受。额外字段、fence、多对象、普通说明与失败均拒绝。官方[百炼结构化输出](https://help.aliyun.com/zh/model-studio/qwen-structured-output)列Qwen3.8-Flash支持；目标网关仍须实测，不因文档支持便宣称本环境通过。

`tools`为显式备选：禁用其他工具、SDK重试和第二次模型请求。**不要设置agent.steps=1**：锁定SDK会在第一次即禁止工具。受控停止后SDK会话可为failed；只有已收到唯一、成功、严格合法的结果工具且停止原因确为阻止下一请求时，才生成`rag_result`。原始参数必须与SDK执行参数一致，不能接受SDK自动丢弃额外字段后的结果。普通failed、重复、取消和超时均失败。两种机制不混用，不自动降级或修复JSON，不自动重放付费请求。

部署使用独立Bun1.4.3进程与服务账号，Secret从`.env.example`的变量注入，模型仅服务端直连汇丰API。不要读取其他模块源码/个人模型配置，不要复制个人`.env`或本机索引。

Linux服务模板是[hbcn-rag-machine.service](../deploy/hbcn-rag-machine.service)，与Python服务分开管理；账号、独立Bun安装、Secret、启动顺序与临时目录清理要求见[部署交接](../deploy/README.md#结构化模式的两个独立服务)。模板存在不代表已安装/常驻上线；运行目录含WASM等完整资产，不依赖主站助手的工作目录。

Linux临时双服务合成验收已完成：与Python RAG共同运行，真实Embedding/hybrid、原生四阶段引用、正常重启持久化与撤回29项通过。目标平台依赖、只读代码与非root启动失败/修订均见[报告17节](../RAG模块流程验收报告.md#17-10月23日追加复审linux独立双服务与完整合成链路)。使用临时DynamicUser、结束全部清理，具名账号模板未安装，不能据此宣称常驻或完整业务通过。

```bash
# 在 rag-service 目录先检查Python模型与锁定Schema一致
python scripts/export-runtime-schemas.py --check
cd machine-runtime
bun install --frozen-lockfile --ignore-scripts
bun run typecheck
bun test
bun run build
bun run --no-install --no-env-file dist/server.js
```

构建包含WASM资产，部署整个`dist`，不能只复制server.js。**dist不是跨平台完全独立包**：SDK导入的平台原生依赖仍需在目标OS/架构按package.json与bun.lock安装；不要复制Windows的node_modules到Linux。Linux x64/glibc实际缺失过锁定的`@opencode-ai/pty-linux-x64-gnu@0.2.0`，运行时自动安装已禁用，须在构建/发布阶段按锁文件准备。安装脚本默认禁止；若所需平台缺原生依赖，应单独评审/安装，不解除整组依赖限制。上游OpenCode SDK/plugin2.0.32、Ajv8.17.1、Bun及上述PTY包为MIT；其他传递依赖及分发notice按实际安装保留，Linux完整依赖/镜像与运维验收另列。这里的模拟模型测试不代表真实模型或业务准确率通过。

RAG服务端配置：`RAG_RUNTIME_MODE=structured`，`ASSISTANT_RUNTIME_URL`指向本进程，`ASSISTANT_RUNTIME_TOKEN`匹配`RAG_MACHINE_RUNTIME_TOKEN`。兼容文本服务用`RAG_RUNTIME_MODE=text`与其原地址；机器服务不实现旧`/runs`，模式不符就绪失败。当前共享服务配置未修改。

| 接口 | 契约 |
|---|---|
| `GET /healthz` | 无模型调用的存活检查，不表示能完成问答 |
| `GET /readyz` | Bearer鉴权；assistant_protocol=2、machine_protocol=1、四阶段schema摘要与配置状态；不产生模型费用 |
| `POST /rag/runs` | Bearer；旧协议2原文/会话字段加machine_protocol=1、stage及schema_sha256；拒绝未知阶段、版本、超量和额外字段 |
| `rag_result` SSE | machine_protocol/stage/schema_sha256、result对象、model_requests=1和stop；不是普通文字回答 |
| `rag_error` SSE | 仅安全错误码；runtime_timeout/execution_incomplete/runtime_request_failed/invalid_structured_result，不回显凭证/正文/异常 |

`plan/assessment/draft/verification`Schema由Python模型导出并随包固定；模型变化时先评审差异再导出、测试、重建，不自动接受客户端任意Schema。请求上限250000字节、证据20条/4000 UTF16单位、会话12条/4000单位，结果24000字符；不静默截断。超时包括等待与执行，默认90秒/并发2，需和RAG单次/总预算、反代超时对齐；限制不是资源或质量的验收结论。

固定诊断只记录阶段/计数/状态码/终态和固定失败类别，不输出请求、原文、响应或任意异常文本。

模型输入、证据和会话仅存在服务自身隔离临时目录与内存；停止后清理自有会话/目录。部署方应配置受限临时盘、日志策略和进程退出后的残留清理，不把SDK会话库作为业务记忆系统。断连/超时后保持占用直到清理，不能先释放再在后台继续计费。

接入说明与实际边界见[INTEGRATION](../INTEGRATION.md)、[规划7.11](../RAG模块优化规划.md#711-rag专用结构化执行适配验证后再启用)、[流程报告](../RAG模块流程验收报告.md)。当前本地两机制测试通过；工具机制真实plan出现额外右花括号而失败，原生Schema在现有授权模型/隔离环境完成两题7次阶段调用：一题四阶段及引用通过，综合题缺依据停止；未切换共享服务或验收整体业务质量。真实业务、法宝、完整服务器部署仍须分别验收。
