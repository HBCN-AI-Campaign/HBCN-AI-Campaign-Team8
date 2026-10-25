# RAG 隔离验收记录 · 2026-10-24

## 结论

**已完成两份获准法规 PDF 在隔离汇丰 RDS/pgvector 上的上传、缓存向量入库、检索引用与原件 HTTP 路由验收。** 两份文档均为 `ready`，低置信度第 8 页未入索引；OCR 来源核验仍标为待复核。真实浏览器流程、获授权人员复核和主站任务权限集成尚未验收。具体边界见文末“本轮新增验收结果”。

## 模型授权口径与集成线交接

RAG 工作树后续规划、配置和验收统一先读根目录 [`AGENTS.md`](../../AGENTS.md) 的“汇丰百炼模型资源指引”。该指引按资源指南、团队申请截图、用户确认、目标环境实际调用和账单分别记录证据，不能互相替代。

- `deepseek-v4.1-flash` 在 Team8 申请清单中，且用户已明确确认受支持；RAG 工作树将它选为常规生成、改写和 Agent 步骤的默认模型。本轮没有调用生成模型，因此这里记录的是授权口径与项目选择，不是本轮实调证明。
- `qwen3.7-text-embedding-flash` 是 RAG 当前默认 Embedding；本轮目标 API 返回 HTTP 200。该次调用的输入量与公开单价估算见下方实测表，实际租户账单未知。
- `qwen3.8-flash` 是资源指南推荐的低价模型，但申请截图没有列出它。助手历史测试中存在一次成功调用记录；这只能证明那次 Assistant runtime/API 环境曾经调用成功，不能单独证明 RAG 当前授权、生产默认或本工作树本轮调用。未经当前授权确认，不将其接入 RAG。
- RAG 不配置专用重排模型；按顶层指引保留 RRF/现有融合方案，除非授权、费用和固定题集质量对照都有证据。

主集成工作树的 `docs/ai-assistant/核心测试集.md:121` 已记录 `qwen3.8-flash` 和 13.34 秒；它是历史助手成功调用证据，但不应被外推为 RAG 调用、当前生产默认或当前授权。为保留原测试事实并明确边界，集成线可将该行替换为：

> | 汇丰历史模型调用 | 历史记录：当时的 Assistant runtime/API 配置使用 `qwen3.8-flash`，对合成任务成功调用（13.34 秒）；本行仅记录该次历史调用，不代表 RAG 调用、当前默认或当前生产授权。模型授权与当前项目选择以根目录 `AGENTS.md` 为准。本轮未改模型链路、未重复调用。 |

## 本轮实测

| 环节 | 结果 |
| --- | --- |
| 扫描件解析 | 第一、二期共 12 页，12/12 页由汇丰云 `hsbc_cloud_paddle` 成功返回。追加核验使用已验证 SHA-256 主机指纹的 SSH 隧道，将临时本地端口转发到 ECS 同机 `127.0.0.1:7888/analyze`；两份材料总耗时 133.24 秒。没有请求本地 OCR，也没有改动云端服务。 |
| OCR 质量 | 两份资料均为 `quality_review`，原因是 OCR 结果要逐单元与原件对照，并非服务失败。第一期正文三页可读；第二期第 1–6 页正文可读，第 7、9 页表头框基本对齐，第 8 页表格识别有明显错序和低分碎片，不能直接放行。 |
| Embedding 烟测 | `qwen3.7-text-embedding-flash`，HTTP 200，1,846 ms，25 输入 tokens，1024 维。按顶层 `AGENTS.md` 的公开价 ¥0.125/百万输入 tokens 估算 ¥0.000003125；实际租户账单未查。 |
| 临时索引 | 两份 PDF 共生成 19 个文本片段，向量维度均为 1024，写入新建的临时 SQLite。文件 SHA256 与原件一致。未修改或复用任何已有 SQLite/RDS 数据。 |
| 两条自然语言查询 | NRA 退汇问题 top-1 命中第一期第 3 页，score 0.7754；国内外汇贷款提前偿还问题 top-1 命中第二期第 2 页，score 0.8667。来源文件名、页码、文档 id 和原件 hash 均可定位；无效零向量返回 0 条结果。 |
| 查询用量 | 两条查询合并为一次 Embedding 请求，HTTP 200，1,405 ms，78 输入 tokens、1024 维；按同一公开单价估算 ¥0.00000975。实际租户账单未查。 |
| 来源链接 | 本地结果包含文件名和页码，原件路径及 SHA256 核对通过；SQLite 试跑不提供产品的原件 HTTP 下载路由，所以本轮没有验证浏览器点击打开原件。 |
| 质量门禁 | OCR 结果仍是 `quality_review`，不能因临时索引命中而视为已批准或已对业务开放。 |

PDF 原件 SHA256：第一期 `c4a12418c4c15953a30049a8e68715dfcdbbe56ae64284b32ba80e251f535924`；第二期 `3b6aad78fd4f5adfa804ba423ce697026dab36c370789794c510ef2f6809ef2d`。

## OCR 原文与坐标核验（追加）

使用与解析器相同的 PDFium `scale=1.5` 重新渲染原 PDF，并将已完成的 Paddle `ocr_blocks.box/poly` 叠加到对应页；这是本地只读可视化，没有重发 OCR、写入数据库、调用生成模型或批准解析。检查的 OCR 输出与两份原件 SHA256、12 页总数、1,394 / 4,025 字符及 54 / 221 个坐标块相符。SSH 连接先校验已配置的 SHA-256 主机指纹，再转发至 ECS 同机 OCR `127.0.0.1:7888`；凭证和主机地址未写入记录。

| 材料 | 页数 | 坐标块 | 页面核对 | 内容观察 |
| --- | ---: | ---: | --- | --- |
| 汇发〔2017〕3号政策问答（第一期） | 3 | 54/54 有框 | 第 1、3 页叠框与原文行位置对齐；全 3 页均无缺框、越界框或退化框 | OCR 正文可读；每页仍保留 `ocr_requires_source_comparison`，不能据此自动批准 |
| 汇发〔2017〕3号政策问答（第二期） | 9 | 221/221 有框 | 第 7、8、9 页叠框与旋转表格文字/说明位置对齐；全 9 页均无缺框、越界框或退化框 | 第 8 页 51 框中 15 框的 Paddle 原始分数低于 0.8（其中 5 个低于 0.5），出现“柳房房明机”等碎片文本；第 9 页 23 框中 3 框低于 0.8（其中 2 个低于 0.5）。表格空白格及窄列文字不能从 OCR 字符结果确认完整性 |

合计 275/275 个坐标块均有合法框；本批原始数据没有“无坐标/无法定位”的 OCR 块。RAG 工作树复核页现已实现单页 PDF 与解析文本并排、OCR 框定位和逐页核对；新解析会保存实际提交图像的像素宽高，界面只按该尺寸绘制通过范围校验的框。当前两份已完成的 OCR 结果没有保存图像宽高，因此旧结果会明确提示“无法定位”，不能靠推测画框；本轮没有重跑 OCR 或写入 RDS。该代码尚未在真实浏览器里用这两份入库记录验收。Paddle `score` 是供应商返回分数，不是校准后的识别准确率。

本次材料是两份法规问答 PDF，不是汇丰第 8 套业务材料；此 OCR/BBox 核验不能替代第 8 套的页面端到端流程验收。

## Business-review 最小调用面

当前 RAG 服务已有以下服务端接口；它们不代表已接入主站，也不授予主站终端用户任务权限。

| 步骤 | 接口 | 用途与边界 |
| --- | --- | --- |
| 提交 | `POST /api/v1/ingestions`（multipart `file`、`scope`） | 可信后端上传；收到 document id/status URL 后再轮询，不把 202 当作 ready |
| 查状态 | `GET /api/v1/documents/{id}` | 获取 `state/stage/sha256/quality`；仅 `ready` 可用于检索 |
| 复核数据 | `GET /api/v1/documents/{id}/quality` | 返回逐页 `page/text/extraction`；新解析的 OCR 页含 `ocr_coordinate_space=submitted_image_pixels`、`ocr_image_width_px`、`ocr_image_height_px` 与 `ocr_blocks[{text,score,box,poly}]`；旧记录可能缺少宽高；要求服务 Bearer 和范围内 reviewer 凭证 |
| 原件 | `GET /api/v1/documents/{id}/source` | 取原 PDF；应由主站后端先校验当前用户/任务权限后代理，不能把 RAG 服务凭证交给浏览器 |
| 记复核结果 | `POST /api/v1/documents/{id}/quality-review` | 传 `expected_sha256/expected_parsed_sha256/expected_report_sha256`、`decision`、实际核对的 `verified_units` 和 `reason`；通过后仍须轮询到 `ready` |

调用方可用 `page` 将解析页关联到 PDF 页；坐标框以 `submitted_image_pixels` 表示，宽高对应 OCR 实际收到的图像。RAG UI 会将旧记录缺失宽高的情况显示为“无法定位”，不会伪造高亮。当前 API 仍返回解析页结构而非独立版本化的 BBox DTO/OpenAPI 子结构；business-review 侧需在服务端映射真实操作者和任务 ACL，再代理原件与复核请求。本轮未修改 business-review 工作树，也未声称该链路已联调。

## 已发现问题

1. 第二期第 7–9 页包含旋转排版的附表。BBox 几何位置正确，但第 8 页 OCR 有明显碎片/低分内容，第 9 页仍有少数低分块；目前不能仅凭框正确或 Paddle 分数批准这几页。
2. 第一次自然语言检索执行后，临时验收摘要脚本错误地读取 `document_name`，而向量库实际返回字段是 `document_keyword`，导致首次结果未落盘。按授权仅重发了两条固定问题向量，没有重新 Embedding 19 个文档片段；修正后的结果已保存到临时验收摘要。
3. 两条问题的首次向量搜索验证使用隔离 SQLite；文末追加验收已在全新 `rag_acceptance_*` schema 通过真实 `/api/v1/ingestions`、PostgreSQL/pgvector 和 HTTP 原件/片段路由复验。React 页面的真实浏览器点击流程、获授权审核员复核和主站权限联调仍未执行。

## 代码与检查

- OCR 客户端使用汇丰云同机/隧道路由 `POST /analyze`；生产 ECS 路径为 `127.0.0.1:7888/analyze`，本地验收通过已固定主机指纹的 SSH 隧道转发。本次两份 PDF 的 OCR 请求成功；先前 UI 中孤立的 `failed` 状态没有对应 request id/日志，不能仅凭本次成功推断该历史失败的根因。
- 后端定向回归：33 项通过；完整本地回归：227 项通过、13 项按配置跳过。运行前清除了 `HBCN_TEST_POSTGRES`，不访问共享 PostgreSQL。
- `git diff --check` 通过；仅报告现有 `app/ocr.py` 行尾转换提示。
- 隔离 API 烟测：`python scripts/smoke-isolated-api.py` 通过，临时启动随机回环端口，验证 health/docs/OpenAPI、鉴权、能力标记和关键字段；脚本禁用 MCP/重排，不访问共享数据库或模型。
- OpenAPI 契约：`python scripts/export-openapi.py --check` 通过，导出快照与服务一致。
- RAG UI 单测：Vitest 4.1.12，29 项通过，90.93 秒；包含无图像尺寸的旧解析记录不绘制 OCR 框的回归测试。通过桌面自带 pnpm 运行。
- UI TypeScript 检查和 Vite 生产构建通过。构建产物写入隔离 `lfc-rag` 工作树的 `app/static/ui-build`，没有触碰用户正在运行的集成工作树 `http://127.0.0.1:8012/ui/`。PDF.js 页面查看器单独按需加载（370.29 kB，gzip 110.26 kB）；主 JS 为 698.12 kB（gzip 226.00 kB），仍有 Vite 超过 500 kB 的体积警告。
- 本轮坐标核对没有重启服务或写入 RDS；尚未在真实浏览器验收上传、复核和 React BBox 高亮，也未完成 RDS 入库或主站任务权限联调。临时 OCR 隧道在请求结束后关闭。

## 后续待办

- 为旋转表格增加可验证的版面/方向处理或可纠错的人工录入流程；若后续重试，需先记录 OCR request id 与前后版本并比较质量，再由获授权人员逐页核对，不因重试自动放行。
- 对历史解析记录补充尺寸时必须重新解析或提供可追溯的原始渲染尺寸；不得从文字框反推页面尺寸。继续在 RAG 或 business-review 的受控页面验证真实 PDF 双向定位和高亮，并定义独立、稳定的 BBox DTO/OpenAPI 子结构。
- 在受控浏览器中验证 PDF 并排原文、真实 OCR BBox 高亮和复核权限；复核操作应由获授权审核员执行。
- 隔离 RAG 服务的 React 入库列表与质量提示已在真实浏览器读取；尚未完成 UI 查询、点击引用及 PDF 页打开。runtime 恢复与剩余联调见下方追加记录。

## 本轮新增验收结果（2026-10-24）

使用两份用户指定 PDF、此前已成功返回的汇丰云 PaddleOCR 页面缓存，以及此前已生成的 `qwen3.7-text-embedding-flash` 1024 维向量缓存；本轮脚本将 OCR 与 Embedding 客户端替换为精确缓存查找，缓存未命中即失败。**本轮没有重新请求 OCR、百炼 Embedding、生成模型、北大法宝 MCP 或重排服务。** 源文件 SHA256 已逐一核对。

| 检查项 | 实际结果 |
| --- | --- |
| 上传流程 | 通过 FastAPI `TestClient` 调用真实 `POST /api/v1/ingestions`，两份原件写入独立 RAG 文件目录和新隔离 schema；上传响应中的 SHA 与原件相同。 |
| 处理状态 | 两份文档均到 `ready`；总计 18 个 pgvector 片段。第 8 页因低置信度比例达到当前机械阈值而排除；RDS 向量表中该页可检索片段数为 0。该阈值尚未用业务标注校准，不能解释为 OCR 准确率。 |
| 自然语言检索 | 固定查询 `755a417652d2` top-1 命中第二期第 2 页，score 0.8667；查询 `0a18a1bd7c21` top-1 命中第一期第 3 页，score 0.7754。均返回最多 5 条候选，未核验 OCR 来源的 `quality_warning=true`。 |
| 原文与引用 | 对两份原件的 `GET /source` 返回体再次计算 SHA256 后一致；逐页解析接口返回 3 页/9 页；两个 top-1 `reader_url` 均成功打开对应 chunk。 |
| 数据边界 | 写入 schema 为 `rag_acceptance_20261024_rag_quality_v3`；没有改动 `hbcn_rag` 或既有 `rag_acceptance_20261024`。`v1` 是令牌类型错误后留下的空初始化 schema；`v2` 是第一次查询预期顺序写错后完成的测试写入；`v3` 是本轮通过的完整测试数据。三个隔离验收 schema 均保留，未执行删除。 |
| 完整流程范围 | 通过的是 RAG HTTP API、后台处理、RDS/pgvector 写入、状态读取、向量检索、引用定位和原件获取。不是生产业务 schema、真实浏览器点击、授权人员复核、模型生成答复或 business-review 联调。 |

复跑只读验证（不重新上传、不重新 OCR/Embedding）：

```powershell
cd code/rag-service
python scripts/run_cached_rds_acceptance.py `
  --env-file 'E:\\2026_AgentStudy\\HBCN-AI-Campaign-Team8\\code\\rag-service\\.env' `
  --cache-dir '<本机临时 OCR/向量缓存目录>' `
  --schema rag_acceptance_20261024_rag_quality_v3 `
  --reuse-ready-schema `
  --source '<第一期 PDF>' --source '<第二期 PDF>'
```

该脚本仅用于隔离验收，不是部署启动脚本。完整新建写入时省略 `--reuse-ready-schema` 并使用一个尚不存在的 `rag_acceptance_*` schema；脚本会拒绝非新 schema，避免覆盖既有数据。

## 追加复验：真实工作台与 runtime 就绪状态

在独立 `lfc-rag` 工作树启动临时回环实例，指向既有隔离 schema `rag_acceptance_20261024_rag_quality_v3`，访问 React `/ui/`。页面成功显示两份法规资料、`ready` 状态、5/13 个可检索片段、OCR 待核验提示及第二期第 8 页排除提示；同时明确提示当前未配置本机解析复核操作员。没有执行批准、撤回或重新解析。

| 核查项 | 结果 |
| --- | --- |
| 数据库就绪 | 认证 `/api/v1/ready` 返回 HTTP 503，报告 `database=ok`、`pgvector=0.8.0.2`、`embedding_column=vector(1024)`，故数据库与向量扩展可用；降级项是 `sdk_runtime=unavailable`。 |
| Runtime 配置来源 | RAG 环境文件配置了 runtime 资源文件；文件存在，服务端 runtime Token 可解析，模型 API 地址与本队百炼 workspace 主机/路径相符。文档不记录任何配置值或凭证。 |
| Runtime 健康 | 配置目标是本机回环服务，但目标端口无监听。带授权 Token 的 `/readyz` 返回 HTTP 502 且没有响应正文/内容类型；绕过代理的 TCP 健康探测为 `ConnectError`。本机 HTTP(S) 代理变量均未设置，因此没有证据表明请求被代理误路由。 |
| 启动门槛 | 资源文件所选模型不在根目录 `AGENTS.md` 确认可用于常规运行的 Team8 模型清单内；现有一次性试用授权不能外推成常规运行授权。当前 RAG 工作树及其他已检查的模块工作树均无 Bun/OpenCode SDK 安装，因此没有擅自改模型、安装依赖或启动服务。 |
| 浏览器查询与引用 | 未执行。工作台查询依赖 runtime；在 runtime 不健康时发起会得到失败结果，不能算真实 Agentic RAG 浏览器验收。之前的缓存隔离验收只证明 RDS 向量检索、引用 reader endpoint 与原件 HTTP 获取，不证明 React 浏览器点击链路。 |
| 数据及服务清理 | 只读重放继续通过，未重新请求 OCR、Embedding、生成模型、MCP 或 reranker。浏览器仅读取隔离验收 schema；未访问 `hbcn_rag` 或其他业务数据。临时 RAG 实例已停止，未改共享服务。 |

### 当前结论

实际浏览器已验证 React 能连接服务并展示真实隔离 RDS 文档和质量状态；真实 UI 查询、引用点击与 PDF 页打开仍未通过。runtime 当前失败点是已配置的本机服务未监听，目标模型也不满足常规调用授权门槛；这不是 RDS/pgvector 故障，也不是本轮模型 API 请求超时。下一次验收前需按根目录 `AGENTS.md` 将 runtime 配置到已授权的生成模型并提供本机 OpenCode runtime 依赖/进程；之后只做一次固定问题的真实 UI 检索、引用打开和 PDF 页核验。不得为绕过此门槛启用未确认模型。

### 继续核验：DeepSeek 授权边界与本机状态（2026-10-24）

用户确认本次若能继续，只允许使用 `deepseek-v4.1-flash` 和现有受控配置。根级模型规则已纠正：`deepseek-v4.1-flash` 是明确支持并有 HTTP 200 实测的生成模型；`qwen3.8-flash` 虽有成功试测记录，但不在申请截图内，用户只授权一次最小可用性/图像输入验证，不能作为日常 RAG 默认或静默回退。

前述 runtime 复查阶段没有读取凭证值、修改配置、启动服务或发起模型/检索请求。当时 `127.0.0.1:8012` 和 `127.0.0.1:8127` 均无监听；RAG 工作树找不到 Bun 可执行文件，也没有 `@opencode/sdk` 安装。之前记录的 runtime 健康检查仍为：RAG `/api/v1/ready` HTTP 503（`database=ok`、pgvector 可用、`sdk_runtime=unavailable`），runtime 目标端口无监听，`/readyz` HTTP 502 空响应，直接 TCP 检查为 `ConnectError`。因此当时没有可用的现有 runtime 让浏览器完成查询、打开引用或定位 PDF 页。

本轮未调用 DeepSeek，也未调用其他模型、OCR、Embedding、MCP 或 reranker；未触碰生产 schema、资料批准/撤回状态或用户正在运行的服务。真实浏览器查询与引用打开仍未通过，剩余缺口是提供运行中的本机 OpenCode runtime 及其依赖，并使用现有受控配置指向 `deepseek-v4.1-flash` 后再做一次固定问题验收。

### 云端隔离预览与只读检索接口（2026-10-24）

按根工作树 `docs/ai-assistant/模块接入.md` 和 `code/assistant-runtime/deploy/preview/README.md` 复核：预览部署记录显示云端 Nginx 仅监听回环 `127.0.0.1:5174`，API 在 `127.0.0.1:8003`，OpenCode runtime 在 `127.0.0.1:8093`；开发机通过 SSH 隧道 `http://127.0.0.1:5177` 访问。历史真实助手问答通过，但同一预览的 `--require-rag --production` 预检失败，`rag_available=false`，且候选包排除了 RAG 实现与数据。

本次对现有隧道只读探测，`http://127.0.0.1:5177/` 返回 HTTP 200；不带审核人员 JWT 请求 `/api/assistant/v1/capabilities` 返回 HTTP 401，符合助手 API 的身份边界。该隧道只暴露助手预览入口，没有证据表明它将 RAG 服务路由到浏览器；也没有直接探测云端 8093 的当前健康状态。历史部署“曾运行”不等于今天 runtime 仍健康。预览不适合作为本轮 Agentic RAG 联调环境，原因是部署明确未配置 RAG；Assistant JWT 和 RAG 服务 token 是不同边界，不可相互替代。

为继续验收无 Agent 依赖的检索能力，本轮使用本地 FastAPI `TestClient` 调用 `/api/v1/query` 路由，路由接入一个只执行 SELECT 的检索适配器；底层连接强制 `transaction_read_only=on`，目标为既有隔离 schema `rag_acceptance_20261024_rag_quality_v3`，查询向量来自已存在的精确缓存。接口鉴权（缺少 service token 返回 401）和响应引用字段检查通过：两条固定查询分别 top-1 命中第一期第 3 页（score 0.7754）和第二期第 2 页（score 0.8667），各返回 5 条结果；第 8 页排除规则未被违反。没有调用 OCR、Embedding、生成模型、MCP 或 reranker，也没有写入 RDS。

这项测试覆盖 HTTP handler、token 门禁、真实只读 RDS/pgvector 排序结果和引用 DTO；它用测试适配器，不等于生产 `PostgresEngine` 生命周期、真实 Embedding API、部署中的 RAG HTTP 服务、Assistant Agent 工具接线或 React 浏览器引用打开验收。当前结论分别为：本机 Bun/OpenCode SDK 缺失；云端助手预览网页经隧道可达、历史 runtime 曾运行但本次未直接核验 8093；预览明确没有 RAG 工具/服务配置；独立 RAG 的只读向量检索与 query 路由契约有条件通过。
