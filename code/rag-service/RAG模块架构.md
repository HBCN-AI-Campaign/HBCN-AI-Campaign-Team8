# RAG 模块架构｜现状、目标与修改入口

> 2026-10-24 更新 · 模块边界与 AI 模块一致：独立服务、HTTP 契约、内部独立更新。本文看图理解；实现、场景与验收看 [RAG模块优化规划](RAG模块优化规划.md)。图描述模块机制，**不表示当前实例全部启用**；本机可试用范围见下图及第 4 节。

## 0. 现在可以试到哪一步

```mermaid
flowchart LR
  U[React 工作台<br/>本机 8127/ui/] --> A[上传与状态 / 原文查看]
  A --> C[缓存验收适配<br/>仅两份指定 PDF / 精确匹配]
  C --> P[生产引擎<br/>汇丰 RDS / pgvector]
  P --> E[2 份资料 / 18 片段<br/>保留 OCR 未核验警告]
  Q[两条固定问题<br/>已验证基础 query 接口] --> P
  U -.当前未接通.-> G[Agentic 问答 / 答案生成]
  G -.待接入当前前端进程.-> R[AI runtime 8094<br/>隔离消费者一次真实生成通过]
```

当前 `http://127.0.0.1:8127/ui/` 返回 HTTP 200；能力接口显示上传、基础检索、原件读取可用，Agentic 编排和答案生成关闭。**可以查看资料和原文，不能当作完整问答版或任意文件入库站点。** 两份指定 PDF 是汇发〔2017〕3号政策问答第一期、第二期。缓存未命中的文件或问题会失败，不代表云 OCR 或模型不可用。本轮只核实 HTTP 与能力声明，没有重新完成浏览器点击验收，也没有部署到汇丰服务器。

补充：随后在独立进程中，已用既有 `SDKRuntime` 接入 8094，以真实 RDS 片段完成一次 SSE 非空回答及短引逐字检查，生成 9.616 秒，OCR/Embedding 外部调用均为 0。8127 未重启，页面问答仍未启用；这次单片段消费验收不等于完整 Agentic 或业务答案覆盖通过，见[消费者真实生成验收](docs/acceptance/2026-10-24-runtime-consumer.md)。

## 1. 总图：知识怎样进去，AI 怎样调用

```mermaid
flowchart TB
  subgraph CALL[调用层：不依赖 RAG 内部代码]
    AI[AI 模块 / 专项 Agent]
    UI[知识库工作台<br/>上传 / 状态 / 原文 / 问答]
  end
  subgraph RAG[RAG 独立模块]
    API[FastAPI HTTP / OpenAPI<br/>服务鉴权 / 参数 / 取消 / 能力声明]
    ING[入库管线<br/>原件版本 → 解析 / OCR → 质量处理]
    INDEX[索引发布<br/>切片 / Embedding / 词法 / 原文位置]
    GRAPH[Agentic 检索<br/>理解与改写 → 混合召回 → 归并与重排<br/>原文覆盖核对 → 有限补查 / 明确停止]
    OUT[证据接口 retrievals<br/>原文 / 引用位置 / 缺口 / 来源状态]
    ANSWER[独立问答 answers<br/>结构化草稿 / 短引 / 支持复核]
    LIFE[资料生命周期<br/>质量 / 版本 / 撤回 / 返回前复查]
    API --> ING --> INDEX
    API --> GRAPH --> OUT
    GRAPH --> ANSWER
    LIFE --> INDEX
    LIFE --> GRAPH
  end
  subgraph DEP[可替换的部署依赖]
    FILE[(原件文件存储)]
    PG[(PostgreSQL / pgvector<br/>文档 / 向量 / 词法)]
    EMB[Embedding 服务<br/>qwen3.7-text-embedding-flash]
    OCR[汇丰云 PaddleOCR<br/>独立解析服务 HTTP]
    RT[OpenCode runtime<br/>deepseek-v4.1-flash]
  end
  AI -->|服务端调用 retrievals| API
  UI -->|本机受控会话| API
  ING --> FILE
  ING --> OCR
  INDEX --> EMB
  INDEX --> PG
  GRAPH --> PG
  GRAPH --> RT
  ANSWER --> RT
  OUT --> AI
  AI -.独立工具，待联合验收.-> LAW[北大法宝 MCP]
```

**RAG 内部会使用模型判断是否需要补查，这就是这里的 Agentic RAG。** 外层 AI 决定何时调用知识库、法宝或其他工具；它与 RAG 的有限检索循环是两个层次。法宝可由 AI 独立调用，已有 RAG 内部法宝适配保留为显式可选项，不是必需依赖，避免双方重复检索。网页是调用方授权提供的文本快照，不能只凭 URL 假装读过网页。

## 2. 入库图：为什么 OCR 后还可能停住

```mermaid
flowchart LR
  U[上传 PDF / Office / 文本 / 图片] --> V[登记范围 / 原件 SHA256<br/>queued → parsing]
  V --> P{能提取原生文字？}
  P -->|能| T[按页 / 工作表 / 章节提取]
  P -->|扫描或图片| O[汇丰云 PaddleOCR<br/>不调用本地 OCR]
  T --> Q{解析质量检查}
  O --> Q
  Q -->|无此类风险| C[机械检查通过]
  Q -->|OCR 待核验但有可用页| R[保留质量警告<br/>按页排除乱码或严重低置信页]
  Q -->|没有安全可索引页面| X[quarantined<br/>显示原因 / 更正后重检]
  R --> H[授权复核：原件与解析对照<br/>逐单元确认 / 拒绝 / 重检]
  R --> S
  H -->|批准原件与解析及报告摘要绑定的版本| C
  H -->|不完整或错误| X
  C --> S[切片 → Embedding → 写入隐藏索引]
  S --> A[事务发布 ready<br/>此时才能检索]
  A --> W[撤回：停止检索与原件访问<br/>在途结果重新检查]
  V -.服务或处理异常.-> FAIL[failed<br/>返回具体阶段 / 原因 / 重试入口]
```

**当前 document-quality-v3 已不再因为使用 OCR 就一律停住整个入库。** 有可用文字的页面可以带警告建立索引；空白、乱码、未映射字形或严重低置信页面排除，全部不可用才隔离。`ready` 仅说明索引可检索，不证明 OCR 准确、资料完整或法规现行适用。授权复核用于确认原件与解析是否一致，不能批准被排除的坏页，也不是贷款审批。缓存缺少有效坐标时明确显示“无法定位”，不得伪造高亮框。

## 3. 查询图：改写、混合检索、多源与有限补查

```mermaid
flowchart TB
  Q[用户问题 + 获准会话背景] --> PLAN[意图 / 指代 / 事实槽位<br/>原问题 + 通用表达 + 中英术语<br/>金额币种保真，不猜未知事实]
  PLAN --> B[独立查询受控并发<br/>默认3路 / 全程预算 / 取消透传<br/>按计划顺序归并]
  B --> V[向量召回]
  B --> L[中文词法召回<br/>hybrid 配置启用]
  PLAN -.显式选择与授权.-> E[法宝适配 / 网页快照<br/>当前非基础链路必需]
  V --> F[RRF / 来源与查询族归并<br/>去重 / 保留版本与定位]
  L --> F
  E --> F
  F --> RR[可选专用 reranker<br/>未部署时明确标为 disabled]
  RR --> CTX[长文窗口 / 分批核对 / 联合覆盖<br/>法规条件 / 反例与冲突 / 缺口]
  CTX --> D{证据足够且运行完整？}
  D -->|有可修复缺口且未超预算| PLAN
  D -->|足够| RESULT[返回原文证据<br/>或生成并复核引用答复]
  D -->|模型失败 / 超时 / 缺依据| GAP[返回具体停止原因与缺口<br/>不把模型失败说成知识库没有资料]
```

默认上限为两轮、六次内部检索；跨语言分支和来源有各自预算。模型核对、生成、复核会增加时延，应分别量测。相关性重排只排列候选；覆盖核对决定是否还缺依据，二者不能互相替代。

## 4. 当前状态与部署边界

| 部分 | 当前事实 / 验收边界 |
|---|---|
| 当前稳定本地提交 | `lfc-rag` 的 `7a98569`；本文更新为本地文档改动，不代表已推送或集成 |
| 当前试用实例 | `127.0.0.1:8127/ui/`，独立缓存验收进程；基础能力开启，Agentic/生成关闭 |
| 入库与基础查询证据 | 两份指定真实 PDF，经真实 HTTP、生产 PostgresEngine 和汇丰 RDS 得到 2 文档 / 18 片段；本轮 OCR、Embedding 使用精确缓存，不是重新调用 |
| OCR 与质量 | 主路径为汇丰云 PaddleOCR；可用页带未核验警告入库，坏页排除，第二期第 8 页未索引；不能宣称完成了人工或法律核验 |
| AI 运行时 | RAG 独立消费者已通过 8094 协议 2 一次真实生成与原文短引检查；8127 前端进程未接线，完整 Agentic 图及业务条件覆盖未验收 |
| 自动化回归 | 后端 231 项：218 通过、13 跳过；前端 31/31；类型检查和构建通过。这些不替代真实浏览器业务验收 |
| 混合召回、多源适配、专用重排接口 | 代码机制存在；当前实例为 vector，法宝与专用重排未启用，不宣称收益已验收 |
| 复杂业务题 | 已记录模型覆盖核对未完成的失败，不能以基础烟测替代 |
| 历史案例 / 经验记忆 | 独立治理机制存在；真实案例授权、用户权限和外层 AI 接线待做，不混进公共法规索引 |
| 汇丰服务器 / 主站联合 UI | 待同事部署和联合实测；本机运行不代表服务器已上线 |

```mermaid
flowchart LR
  CLIENT[业务系统 / AI 模块] --> GW[主站身份与任务授权<br/>服务端接入适配]
  GW --> R[RAG 单实例 / 单 worker]
  R --> D[(独立 schema + 原件卷<br/>一致备份与恢复)]
  R --> M[模型 / OCR / Embedding API]
  OPS[部署同事] -.配置 / ready 检查 / 场景验收.-> R
  OPS -.后续：持久队列 / 多实例设计.-> SCALE[扩容方案，未实现]
```

## 5. 修改入口

| 模块 | 源码与职责 |
|---|---|
| HTTP 与权限 | `app/main.py`、`app/backend_api.py`、`app/reference_security.py`：服务调用、受控工作台、复核范围授权 |
| 解析与质量 | `app/parsing.py`、`app/ocr.py`、`app/document_quality.py`：提取、OCR、风险报告 |
| 文档与索引 | `app/document_store.py`、`app/postgres_engine.py`、`app/lexical_index.py`：状态、批准、Embedding、索引发布与撤回 |
| 查询与归并 | `app/query_plan.py`、`app/retrieval_fusion.py`、`app/rerank.py`：保真改写、RRF、重排 |
| Agentic 与证据 | `app/answer_graph.py`、`app/evidence_context.py`、`app/evidence_assessment.py`：有界循环、长文覆盖、停止原因 |
| 法规与引用 | `app/legal_applicability.py`、`app/answer_draft.py`、`app/answer_verification.py`：用途门禁、结构化答复与短引复核 |
| 外部来源与 UI | `app/pkulaw.py`、`app/web_context.py`、`ui/src/`：可选来源、上传/对照/问答页面 |

接口字段只维护在 [API_CONTRACT](API_CONTRACT.md) 与 OpenAPI；部署只维护在 [deploy/README](deploy/README.md)，避免复制多份相互矛盾的规格。
