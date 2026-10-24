# RAG：第 8 套最小业务流程交接

2026-10-24，Asia/Shanghai。工作树 `lfc-rag`，本轮起点 `6107955`。只交接实际证据，不将法规查询测试算作第 8 套业务闭环。

## 本轮更新：前端失败已修复，生产引擎真实 HTTP 已通过

本段更新下方历史限制；不是第 8 套业务页面验收。

- 上轮 `App.test.tsx` 的 4 项失败源于测试辅助函数从整个 document 取第一个 textarea，误命中 Ant Design 留在 body 的隐藏测量框。现排除 `aria-hidden=true`，保持网页来源、断流、仅证据和缺原件等断言；同一完整文件 **14/14 通过**，没有删除用例或放宽业务断言。
- 运行 `scripts/accept_cached_http.py`，启动独立 uvicorn 子进程，通过真实 TCP/HTTP 调用现有 FastAPI 路由及生产 `PostgresEngine`、`PGVectorStore`，写入新隔离 schema `rag_acceptance_20261024_http_v1`。没有替换查询函数、引擎、SQL或数据库；只用原件哈希和原文精确匹配的既有 OCR/Embedding 缓存替代收费依赖调用，未命中即失败。
- 两份真实授权 PDF：上传 202 → 后台处理 → `ready`，分别 5/13 片段；重复上传 `created=false` 且 id 不变；两条 `/query` 返回 200 并命中预期页；原件 `/source` 返回 PDF 字节哈希一致；`/content?chunk_id=...` 定位正确；无凭证查询 401；`/ui/` 返回 200。低质量第 8 页不出现在结果中，OCR 未复核警告保留。
- 最新来源 ID、问题、页码、得分及测试边界见 [生产 HTTP 验收 JSON](../code/rag-service/docs/acceptance/2026-10-24-production-http.json)。下方旧来源 ID 属于之前的隔离 schema，不要混用。
- 本地 `http://127.0.0.1:8127/ui/` 是此次保留运行的**缓存专用验收实例**，只接受缓存覆盖的两份文件及固定问题，不能当成通用生产站点，也未部署到汇丰服务器。模型 runtime 在此验收中显式关闭，不调用高级检索/生成模型；恢复工作由服务器管理线负责。
- 本轮完整回归：后端 231 项运行，218 通过、13 按配置跳过；前端 31/31 通过；OpenAPI 快照检查、TypeScript/Vite 构建通过（已有大包警告保留）。
- 本轮没有浏览器点击上传或 PDF 解码验收，`/ui/` 的 HTTP 200 只证明页面产物可加载；不冒充真实页面验收。业务线不需等待该验收实例，可继续第 8 套主流程。

真实 HTTP 复跑：使用下方同样的 `$pdf1`、`$pdf2` 与 env/cache 路径，将脚本换成 `scripts/accept_cached_http.py`，选择一个**尚不存在**的 `rag_acceptance_*` schema，并加上 `--port <空闲回环端口> --output <私有证据路径>`。新脚本不使用 `--reuse-ready-schema`，目标 schema 已存在会拒绝启动；默认检查完即停止子进程，显式 `--keep-running` 才保留。缓存、凭证和原件不提交；普通生产启动仍走部署文档，禁止用缓存测试启动器替代。

```mermaid
flowchart LR
  H[真实 HTTP 客户端] --> U[uvicorn / FastAPI]
  U --> P[生产 PostgresEngine]
  P --> R[汇丰 RDS / PGVectorStore]
  P --> F[隔离原件目录]
  P --> C[精确 OCR / Embedding 缓存\n未命中即失败]
  R --> E[页码 / chunk / 质量警告]
  E --> H
```

## 先继续业务主流程

**RAG 不是第 8 套页面导入、解析、字段比对、审核报告的硬依赖。** 当前业务审核 `SharedAIJudgment` 自行提供规则原文和授权任务字段，未调用 RAG；主站助手的知识适配是可选追加，失败时保留任务材料与规则结果。因此业务审核线应继续第 8 套 7 份材料从页面导入到报告，再扩第 9、10 套，不等待 RAG Agentic runtime。

- 第 8 套原件属于任务资料，不上传共享知识库；规则/法规资料与任务 ACL 分开。
- 缺坐标显示“无法定位”，低质量字段只使相关检查保持待核实；其他可执行检查及含未决事项的报告应继续。完成处理流程不等于整笔审单通过。
- 第 8 套名称关系及提款/支付覆盖不足仍需核对，不因 RAG 返回参考材料而放行。
- 本轮未操作业务页面、任务数据库或审核分支，不宣称第 8/9/10 套页面验收通过。

## 一条真实来源证据

问题：**企业可以提前偿还已结汇使用的国内外汇贷款吗？哪些情况下可以购汇偿还？**

| 项目 | 本轮结果 |
|---|---|
| 真实检索资源 | 汇丰 RDS PostgreSQL/pgvector，隔离 schema `rag_acceptance_20261024_rag_quality_v3` |
| 固定问题向量 | 既有 `qwen3.7-text-embedding-flash` 1024 维缓存；未重新调用模型 |
| 命中来源 | 汇发〔2017〕3号政策问答（第二期），第 2 页 |
| 原件 SHA256 | `3b6aad78fd4f5adfa804ba423ce697026dab36c370789794c510ef2f6809ef2d` |
| document_id | `35db3349-175e-407e-b14f-13b60920875b` |
| chunk_id | `f8d0388c-25a3-49be-9de5-76b6eff6b080` |
| score | `0.8667`，相似度，不是答案准确率 |
| 质量状态 | `quality_warning=true`：OCR 原文未人工核验，不能当作已核实的现行适用法规 |
| HTTP 层 | FastAPI TestClient `/api/v1/query` 返回 200；无服务令牌返回 401 |
| 明确测试边界 | 本轮 HTTP 查询用显式只读 SQL 适配器；不证明生产 PostgresEngine 全链路、真实浏览器、生成模型或业务审核联调 |

来源定位：`/api/v1/documents/35db3349-175e-407e-b14f-13b60920875b/source`；片段定位：`/api/v1/documents/35db3349-175e-407e-b14f-13b60920875b/content?chunk_id=f8d0388c-25a3-49be-9de5-76b6eff6b080`。这些是隔离验收数据的相对路由，不是已部署公网地址；浏览器不能拿服务 Token，消费者须通过自身授权网关访问。

本轮还复跑了工作树现有 `scripts/run_cached_rds_acceptance.py --reuse-ready-schema`：2 份 ready 文档、18 个向量片段；第二期低质量第 8 页可检索片段为 0；另一个固定查询命中第一期第 3 页。两份原件 HTTP 返回 SHA 与上传原件一致，reader 路由能定位对应 chunk。该脚本使用既有 OCR/Embedding 精确缓存及 TestClient，并非本轮重新调用 OCR/Embedding 或真实浏览器上传。

现有工作树复跑命令（缓存和未提交脚本尚非可移植发布物）：

```powershell
$repo = 'C:\Users\28462\.codex\worktrees\team8-lfc-modules\rag'
$pdfDir = 'E:\2026_AgentStudy\Python_code\HBCN_AI_Campaign_Team8_Clever\汇丰竞赛8组共享文件夹\01_汇丰业务文件\流贷等第一个文件夹'
$pdf1 = Join-Path $pdfDir '《国家外汇管理局关于进一步推进外汇管理改革完善真实合规性审核的通知》（汇发〔2017〕3号）政策问答（第一期）.pdf'
$pdf2 = Join-Path $pdfDir '《国家外汇管理局关于进一步推进外汇管理改革完善真实合规性审核的通知》（汇发〔2017〕3号）政策问答（第二期）.pdf'
Set-Location "$repo\code\rag-service"
& .\.venv\Scripts\python.exe scripts/run_cached_rds_acceptance.py `
  --env-file 'E:\2026_AgentStudy\HBCN-AI-Campaign-Team8\code\rag-service\.env' `
  --cache-dir 'C:\Users\28462\AppData\Local\Temp\rag-acceptance-evidence-79875eaadd5a4bc4b6f61330761f5c16' `
  --schema rag_acceptance_20261024_rag_quality_v3 --reuse-ready-schema `
  --source $pdf1 --source $pdf2
```

## 本轮阻断修复与验收

本机 RAG 环境中 runtime 配置存在，但鉴权健康检查 `health_ready=false`；这只说明该目标当前未就绪，不等于汇丰模型或 OCR 不存在。本轮没有诊断该 runtime 不可用的根因，也不重复请求其他模型。

原能力接口只按引擎类型把 Agentic 编排、生成回答和增强检索全部报告可用；现改为由无模型费用的 runtime 健康检查决定。基础 `/query`、资料入库和原文读取能力独立保留。工作台在 runtime 未就绪时禁用提问，并说明原因和仍可使用的能力。

- 后端回归：231 项运行，218 项通过，13 项按配置跳过；跳过不算通过。
- 新增前端交互回归：runtime 不可用时禁用提问，资料入库仍可用；定向 1 项通过。
- 随后整份 `App.test.tsx` 复跑：14 项中 10 项通过、4 项失败（网页来源引用、断流提示、仅证据模式、缺原件提示）。失败涉及 DOM 元素/等待断言，根因尚未确认；不能用定向通过或构建通过覆盖它们，也不宣称完整前端回归通过。本轮不据此推送稳定快照。
- TypeScript / Vite 生产构建通过；已有大包警告保留，不在本轮优化。
- 未启动常驻服务；未推送、合并 main 或覆盖业务审核线文件；已有工作树改动分别保留。

## 调用方下一步

当前可参考上述真实来源证据，但不能把隔离法规库标为正式业务规则库已联通。助手当前消费的是 `/retrievals`、`business_rules`、`knowledge_base`、`reference`；本次测的是 `/query`、`law`，两者不能混报。

业务审核线继续第 8 套页面导入及报告，不等待本模块。确有业务规则知识查询需求时，再提供具体问题、授权规则原文和来源范围；届时验收真实 `/retrievals`、模型及主站授权网关，缺口原样透传，不将候选片段变成审批结论。
