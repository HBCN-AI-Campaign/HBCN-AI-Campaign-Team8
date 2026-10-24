# RAG 消费者真实生成验收

2026-10-24 17:46（Asia/Shanghai）。基线 `7a98569`，分支 `lfc-rag`。本轮只在独立 Python 进程注入配置，未重启或修改 8127 缓存验收服务，未改业务线、运行时实现、根工作区配置或 main，未推送。

**结论：证据 → 既有 SDKRuntime → 协议 2 SSE → 非空答案 → 原文短引与来源匹配，通过一次真实验收。** 这不是完整 `/answers` Agentic 图、React 页面问答或真实业务审核验收。

```mermaid
flowchart LR
  Q[固定问题 / 精确查询向量缓存] --> P[生产 PostgresEngine<br/>汇丰 RDS 隔离 schema]
  P --> E[政策问答第二期第 2 页<br/>真实片段 / 原件哈希验证]
  E --> S[既有 SDKRuntime.complete<br/>只发起一次 runs 请求]
  S --> R[8094 协议 2 runtime<br/>已授权证据工具]
  R --> A[SSE assistant_result.answer<br/>非空 / 9.616 秒]
  A --> V[引用 ID 与 4 条短引逐字检查<br/>保留 OCR 未核验与条件缺口]
```

| 检查 | 实际结果 |
|---|---|
| 参考交接 | 根工作区 `docs/integration/AI运行时恢复交接-20261024.md`；8094 对应助手交付 `5702c9f` / `ee711e2` |
| 环境 | RAG 自己的 `.venv/Scripts/python.exe`；单独进程，结束即退出 |
| 就绪 | 带服务凭证 `GET http://127.0.0.1:8094/readyz` HTTP 200，ready / configured=true / assistant_protocol=2 |
| 生成契约 | 既有 `app.runtime_client.SDKRuntime.complete` 原样调用 `POST /runs`；HTTP 200，`text/event-stream` |
| 证据消费 | SSE 记录 `read_authorized_evidence` running → completed，result_count=1；随后 `assistant_result` 非空 |
| 检索来源 | `rag_acceptance_20261024_http_v1`，第二期第 2 页；document/chunk/原件哈希及 reader 路由见相邻 JSON |
| 引用 | 回答只出现已提供的 `[1]`；4 条 10–120 字短引均为该片段中的连续原文；原始 PDF 哈希匹配 |
| 次数与时延 | SDK runs 1 次，生成段 9.616 秒；OCR 0 次、Embedding 外部请求 0 次，复用 1 条精确查询向量 |
| 原有数据 | 两文档 id、hash、状态、片段数量、updated_at 前后相同；未重新入库或撤回；引擎初始化沿用原有幂等建表检查，不执行删表/清理 |
| 前端服务 | 8127 仍由 PID 27704 监听；本次没有给它注入 runtime 配置，页面问答仍未启用 |
| 费用 | SSE 未返回 Token/账单/底层模型调用次数；实际费用未知，不把一次 runs 当成只发生一次底层模型请求 |

## 答案质量边界

真实问题是“企业可以提前偿还已结汇使用的国内外汇贷款吗？哪些情况下可以购汇偿还？”。只传入 top-1 片段，原文在“如货物贸易出口确实无法……”处截断。模型返回可见原文中的偿还原则，并明确后续例外条件未展示、需核对原文；没有编造完整例外条件，同时保留“OCR未核验，不作现行效力判断”。

因此，本轮**消费者传输、取证与短引检查通过，但问题的全部业务条件尚未覆盖**。逐字短引和 ID 检查也不等于对每一项总结进行了独立语义评分。补齐上下文、Agentic 有限补查及更完整问题集应在后续授权轮次验收；本轮不加第二次生成请求。

## 复现与接入

消费者进程在导入 `app.config` 前设置：

```text
ASSISTANT_RUNTIME_URL=http://127.0.0.1:8094
ASSISTANT_RUNTIME_RESOURCE_FILE=E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/assistant-runtime/.env
ASSISTANT_RUNTIME_TOKEN=<留空，由上述私有文件读取，不复制凭证>
```

资源文件只在服务端读取；本机回环地址不能用于另一台服务器。部署时使用部署方确认的内部地址和受控环境变量，不能把此路径原样当成云端配置。`readyz` 成功后仍须走真实证据请求，不能仅凭健康状态声称消费成功。

在 `code/rag-service` 使用自己的 venv 执行脚本 `scripts/accept_runtime_consumer.py`，参数如下：

| 参数 | 本轮值 |
|---|---|
| `--env-file` | `E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/rag-service/.env` |
| `--runtime-resource-file` | 上述助手运行时私有配置文件 |
| `--cache-dir` | `C:/Users/28462/AppData/Local/Temp/rag-acceptance-evidence-79875eaadd5a4bc4b6f61330761f5c16` |
| `--schema` | `rag_acceptance_20261024_http_v1`，必须已经包含两份 ready 验收文档 |
| 两个 `--source` | 共享资料夹 `01_汇丰业务文件/流贷等第一个文件夹/` 下的汇发〔2017〕3号政策问答第一期、第二期 PDF；脚本核验固定 SHA256 |
| `--output` | 新建的私有或脱敏结果路径；已存在则拒绝执行，防止误重复花费 |

脚本不建立常驻服务、不上传文件、不触发 OCR，查询向量未命中即失败；生成失败也不重试或换模型。收费重跑需属于新的有界验收授权，不能为了复查报告再调用模型。本轮证据是 [JSON](2026-10-24-runtime-consumer.json)，不包含密钥、Token 或数据库连接串。
