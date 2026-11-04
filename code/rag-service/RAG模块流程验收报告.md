# RAG 模块流程验收报告

> **历史报告提示（2026-10-28）**：本文开头的 0.5.1/1.3.1 与 0.5.2/1.3.2 是当时的候选基线，后续章节保留旧测试和失败证据。当前服务/契约版本、合入状态以及主站页面尚待验收的结论见[《RAG模块当前状态》](../../docs/rag-service/RAG模块当前状态-20261028.md)。

> 2026-10-22—23 · 对照[架构](RAG模块架构.md)与[优化规划](RAG模块优化规划.md)。基线服务0.5.1、HTTP契约1.3.1；第8—10节为0.5.2 / 1.3.2候选工作区，未提交、推送或部署。整体goal进行中；本轮通过不等于完整业务验收或服务器上线。

最新资料处理见第26节：4份26页真实OCR已完成；21份候选当前3份机械检查通过、16份需原文对照、2份旧DOC待转换，未上传或Embedding。第27节根据用户反馈补私网开源/LLM重排路线，不要求必须开通百炼，尚未部署或验证质量。第24节定位第8/9/10套并建未审批清单，当前交付总表见规划6.1。最近运行代码变更/回归见22节：补Cohere/DashScope协议及失败早停，首次真实请求403未通过可用性/质量验收；该轮Python264通过/16跳过不是23—27节新增测试。独立业务标签、真实资料批准、重排资源、汇丰常驻部署及主站联调仍开放。未提交/推送、切换共享服务或操作main。

## 1. 基线失败与修改

| 场景 | 发现的问题 | 修改 / 复测结论 |
|---|---|---|
| S03/S05 用户政策PDF | 3页已vision_ocr，但旧页面无复核入口、审核主体未配置 | 补原件对照、逐单元确认、批准/拒绝/重检；配置本机7天操作员，未自动批准真实政策文件 |
| S12 模型异常 | assessment_unavailable误说成知识库无证据 | 区分模型失败、异常格式、超时、输出预算不足；机制测试通过 |
| 文档一致性 | 图片总览缺质量分支，多份旧基线并存 | 统一两份Mermaid主文档；删旧ARCHITECTURE入口与两组PNG/SVG共4张重复图；旧规划标历史，保留历史证据 |
| S13 复杂业务题 | 流贷/固贷用途题116.28秒，20候选窗口、0可展示来源，覆盖核对未完成 | **仍未通过**；简单合成问题通过不能替代，先定位再固定原题复验 |
| OCR首次尝试 | 两页合成扫描件首次failed，仅有泛化错误 | 根因未取证，不能归咎网络；补页号、超时/连接/HTTP/截断安全诊断；一次授权重检41.78秒识别完成，不宣称根因已修复 |
| 浏览器等待 | 首次批准202后测试过早读取processing，审计断言失败；样本随后撤回 | 改显式HTTP轮询，核验ready/片段数/主体；新样本复测通过。取消烟测同步改严格核验并通过 |

## 2. 分层结果

| 验证 | 实际结果 | 证明范围 / 局限 |
|---|---|---|
| 后端默认完整回归 | 204项：191通过、13跳过；11.659秒 | 机制与契约；跳过不算通过 |
| 后续OCR诊断相关回归 | test_document_quality 6项通过，0.169秒 | 完整回归后新增诊断，针对截断/HTTP错误不泄露响应等复验 |
| 真实PG审批/发布 | opt-in test_quality_review 5项通过，420.424秒 | 随机隔离schema；真实PG，合成解析/Embedding；覆盖三摘要、范围、发布屏障、撤回 |
| React交互 | 2文件21项通过，99.44秒 | 完整确认、部分禁用、冲突失效、未配置授权、请求契约；初次超时后定位改组件测试，完整页面另做浏览器验证 |
| 生产构建 | TypeScript与Vite通过 | 主bundle约696KB有体积提示；无首屏/无障碍/负载结论 |
| 浏览器+FastAPI | 通过 | 真实Cookie/SSE/页面/路由，合成模型/DB/OCR；覆盖引用、错误/取消、上传/撤回、对照/批准/拒绝/重检、移动布局 |
| 真实OCR/Embedding/增强检索 | 两页合成扫描PDF流程通过 | 真实视觉模型、Embedding、PG与SDK；不是业务金标，未做此样本最终回答生成 |
| 接口/依赖 | OpenAPI快照检查、pip check通过 | 新增可选字段；不是完整安全审计 |
| 主站 / 汇丰服务器 / 专用重排 / 法宝 | 本轮未验收 | 不计通过；当前本机vector，法宝与专用重排未启用 |

各层不能相加成“业务全部通过”。原有16项基础HTTP结果见[前次实测](ACCEPTANCE-2026-10-22.md)，不替代本报告。

## 3. 真实依赖样本与耗时

自制两页纯图片PDF含唯一标识、USD 5000、金额不符停止处理、不得改币种等已知文字，无客户数据或真实政策。程序逐页比较OCR与生成原稿（仅归一空白），核对原件SHA，在真实浏览器逐页确认；这是合成原稿对照测试，不冒充人工批准真实银行文件。

```mermaid
flowchart LR
  PDF[两页合成扫描PDF] --> OCR[视觉OCR<br/>47.28秒]
  OCR --> HOLD[quality_review<br/>0可检索片段]
  HOLD --> CHECK[逐页对照 / 三摘要绑定<br/>零确认或部分确认禁止批准]
  CHECK --> APPROVE[明确批准202]
  APPROVE --> READY[真实Embedding / PG发布<br/>57.016秒 / 2片段]
  READY --> QUERY[向量查询命中本文件<br/>14.769秒]
  QUERY --> AG[Agentic增强检索<br/>120.98秒 / sufficient / 2来源]
  AG --> WITHDRAW[撤回成功 / 原件404]
```

原流程13个检查通过；重启后的补查也确认该样本不再被检索到，/docs可访问，共15个检查。[机器摘要](docs/acceptance/2026-10-23-live-ocr.json)。原稿/完整日志在忽略目录data/flow-acceptance。样本已撤回，不可再以该ID测试成功检索；需按S03—S05创建新样本。

这只覆盖两页清晰英文，未证明中文扫描、手写、复杂跨页表格或长页OCR质量；首次OCR失败保留。简单增强检索约121秒是明确时延缺口，不能只因sufficient就称体验优秀。

## 4. 复现与交接

1. 模块根目录运行 `python -m unittest discover -s tests -v`；隔离PG需测试账号和显式HBCN_TEST_POSTGRES=1，不用正式业务库作测试集。
2. ui目录运行 `npm test && npm run build`；按[工作台说明](ui/README.md)配置Playwright/Edge后运行 `node scripts/smoke-ui.cjs`，只启停自己的合成服务。
3. 按[部署说明](deploy/README.md)配置真实依赖与本机复核profile，key不进浏览器。上传带唯一标识的两页合成扫描件，等quality_review，对照原件；先验未确认/部分确认不能批准，再完整确认批准。
4. 202后轮询实际ready、chunk_count>0并核验主体/版本；用唯一标识问/query和/retrievals，核对原文页码/事实/充分性；最后撤回，验原件不可读、后续检索不含该文档。

本机8012依赖临时进程和SSH，不是服务器常驻部署。执行环境切换后确认8012无监听、补查被拒绝连接；重新启动后，本次/health确认0.5.1、/docs返回200、带会话/ready返回200且sdk_runtime=ready，撤回文档不再命中。历史通过不代替当前存活，也不能据此承诺永久在线。

## 5. 剩余项与审核顺序

- 先量测规划/召回/覆盖批次耗时、模型终止原因与资源；runtime单次45秒和RAG单次90秒/总240秒差异仅是待核对配置，尚未证明为复杂题根因。先诊断再改预算/并发，不删质量核对或静默换弱模型。
- 固定复杂业务失败题；第8/9/10套需业务方确认授权、答案、证据页、案件族holdout，故意造错资料本身不是金标。
- OCR分级自动放行未实现；hybrid真实对照、专用rerank、外部来源冲突/现行性需单独验收。
- AI真实身份/任务ACL、法宝联合调用、Linux/Docker部署、持久队列/恢复备份、并发负载待取证；不改队友业务逻辑，不合入main。

本轮交付范围仅为RAG模块、相关契约与报告；发布固定lfc的实际Git提交，不将工作区修改当成已部署。整体goal保持active，未宣告全面完成。

## 6. 10月23日追加复审：召回并行，模型失败保留

改动以f43be99为基线，仅限RAG内部召回及配置、图与说明；通过已有LangChain Runnable.batch并行独立查询，默认3路。HTTP契约保持1.3.1，部署时仍须固定新的lfc提交；本机已有常驻进程不会因源码提交自动更新。

| 同一道复杂业务题，真实依赖 | 串行基线 | 并发3路 |
|---|---:|---:|
| 初始化（图外，单列） | 52.218秒 | 58.640秒 |
| 问题理解与改写SDK | 18.656秒 | 15.735秒 |
| 召回节点跨度（含归并后生命周期检查） | 53.719秒 | 35.188秒 |
| 核对前生命周期检查 | 3.859秒 | 3.203秒 |
| 原文核对SDK，均未返回答案 | 51.094秒 | 48.797秒 |
| 图内总耗时 | 127.500秒 | 103.250秒 |
| 查询数 / 候选窗口数 | 4 / 20 | 4 / 20 |
| 停止原因 / 最终可展示来源 | assessment_unavailable / 0 | assessment_unavailable / 0 |

这是固定问题“流动资金贷款和固定资产贷款的用途限制分别是什么？”的一次前后观察，不是稳定性能基准。相同scope、top_k、模型/图预算；两次模型重新改写，未冻结具体查询与候选身份，因此候选数量相同不证明相关性相同。Embedding与SQL为嵌套计时，不能与节点总耗时相加。并发时部分单路耗时反而增加，需要后续评估数据库池/网络/限流，不据此承诺多用户吞吐。[无正文机器摘要](docs/acceptance/2026-10-23-retrieval-latency.json)。

机制回归：完整默认套件207项（194通过、13跳过），40.322秒；最后补齐排队截止测试后，当前并发专题4项全部通过，0.358秒。专题覆盖逆序完成仍与串行结果一致、全局查询预算、跨线程取消与等待清理、首错后停止排队I/O、总预算耗尽后不启动排队查询或模型核对。最后修改未重复完整套件，不能写成208项完整通过。无UI代码变更，未重复UI构建；此前构建结果仅对应上一轮UI。

本轮隔离HTTP烟测通过：实际服务启动、health/docs/OpenAPI、来源/重排契约和鉴权；该烟测不调用共享数据库或真实模型，不能替代上表的真实依赖失败结果。

**复杂业务题仍未通过。** 当前presented_windows/batch_count只累计成功核对的批次，0不表示从未向模型提交原文；本次确有核对调用，但未取得可校验输出。源码可见runtime的空answer可能来自超时、执行失败或成功后无最终文本；RAG目前仅报通用空答。必须取得上游安全终止状态后再修改预算或接口，不能仅凭约49秒推断根因。本轮未改共享assistant-runtime或放松覆盖、引用、撤回检查。

## 7. 10月23日隔离分支复验：ceafa40

本次在 `lfc-rag` 独立 worktree、基线 `ceafa40` 复验；工作区起始干净。Python 3.13 虚拟环境按 `requirements-dev.txt` 安装依赖后执行 `python -m unittest discover -s tests -v`：**208项，195通过、13跳过、0失败**。跳过项需要 opt-in 的隔离 PostgreSQL schema 或显式外部语料路径；因此 PostgreSQL FTS/并发撤回真实数据库测试仍未执行。此套测试主要是合成数据、Mock/故障注入，不代表业务金标准、真实模型或法宝调用。

RAG UI 在本隔离 worktree 安装锁定依赖后，`pnpm exec vitest run --maxWorkers=1` 通过：2个文件、21项、0失败，耗时130秒。`pnpm build` 通过（TypeScript 与 Vite）；产物主 JS 约696 KB，Vite 提示超过500 KB拆包建议，记为非阻断优化项。默认并行 worker 首轮超过40秒无输出后中断；单 worker 完整复验通过，保留时延供后续诊断。

长期 Goal 工具仍返回既有目标为 `blocked`，并拒绝新建重复目标；当前工具没有把 `blocked` 重新设为 `active` 的操作。本轮按交接要求继续复验，但不伪报 Goal 已激活。此前相关执行记录有远端 compact stream 在完成前断开的失败；当前隔离工作树已正常加载，`lfc-rag` HEAD 为 `ceafa40`，并非代码树未加载或有隐含新提交。

目标服务器状态由只读交接核查提供：`/opt/hbcn-rag` 与 `/etc/hbcn-rag/rag.env` 不存在，8011 连接拒绝。故 Linux/云端启动、health/ready、主站→RAG 请求、持久化和恢复演练全部 **pending**；不执行部署或服务器修改。当前专用 reranker 也没有可用配置/服务证据；接口机制测试通过不代表 rerank 已启用或质量优于 RRF。

## 8. 10月23日补充复验：启动恢复与索引失败

### 跳过项及本机环境

完整 Python 回归为 **211项：198通过、13跳过、0失败**。13项逐项跳过原因如下；启用测试标记仍必须同时提供专用、可丢弃的隔离库或语料，标记本身不是安全证明。

| 测试 | 跳过原因 |
|---|---|
| `test_hybrid_retrieval.HybridPostgresTests.test_live_lexical_hybrid_and_lifecycle` | 未设 `HBCN_TEST_POSTGRES=1`；需隔离 PostgreSQL 验证真实 FTS、索引回填与 scope 过滤 |
| `test_document_lifecycle.DocumentLifecyclePostgresTests.test_withdrawal_atomically_blocks_both_channels_readers_and_stale_vector_results` | 同上；需真实 PG 验证事务撤回、向量/词法读屏障 |
| `test_document_lifecycle.DocumentLifecyclePostgresTests.test_withdrawal_during_indexing_fences_final_publication` | 同上；需真实 PG 验证撤回与索引发布竞态 |
| `test_document_lifecycle.DocumentLifecyclePostgresTests.test_ordinary_ingestion_can_publish_then_withdraw_without_erasing_original` | 同上；需真实 PG 验证发布/撤回生命周期 |
| `test_document_lifecycle.DocumentLifecyclePostgresTests.test_graph_withdrawal_during_generation_suppresses_answer_and_original_evidence` | 同上；需真实 PG 验证生成期间撤回后不发布答案/证据 |
| `test_document_lifecycle.DocumentLifecyclePostgresTests.test_evidence_only_graph_rechecks_after_assessment_and_cannot_claim_sufficiency` | 同上；需真实 PG 验证证据复核期间撤回 |
| `test_quality_review.QualityReviewPostgresTests.test_pending_content_not_embedded_until_exact_review_and_uses_reviewed_text_without_reocr` | 未设 `HBCN_TEST_POSTGRES=1`；需真实 PG 验证逐单元批准、复用核验文本再入库 |
| `test_quality_review.QualityReviewPostgresTests.test_invalid_text_and_changed_original_are_never_embedded_and_withdrawn_review_is_blocked` | 同上；需真实 PG 验证原件变更/撤回对复核和入库的阻断 |
| `test_quality_review.QualityReviewPostgresTests.test_http_review_requires_separate_live_scope_bound_key_and_rejects_forged_identity` | 同上；需真实 PG 验证 HTTP 复核授权及 scope 绑定 |
| `test_quality_review.QualityReviewPostgresTests.test_changed_parsed_units_invalidate_approval_and_rejection_never_enqueues` | 同上；需真实 PG 验证解析版本变化和拒绝后的队列状态 |
| `test_quality_review.QualityReviewPostgresTests.test_legacy_ready_sources_are_hidden_until_explicit_recheck_and_withdrawal_cannot_be_rechecked` | 同上；需真实 PG 验证旧 ready 隔离、显式重检和撤回单调性 |
| `test_reference_governance.ReferencePostgresTests.test_real_fts_transactions_publication_race_and_source_revocation` | 未设 `HBCN_TEST_POSTGRES=1`；需真实 PG 验证参考治理 FTS 事务、发布竞态和撤销 |
| `test_ragflow.RAGFlowClientTests.test_external_manifest_corpus_when_explicitly_configured` | 未设 `HBCN_TEST_SOURCE_ROOT`；需调用方显式提供含11份批准测试文件的外部语料根目录 |

隔离 worktree 没有 Docker/Podman、PostgreSQL 服务/客户端或本地 5432 监听；RAG 数据库 URL、数据库资源文件、SSH 隧道资源文件也均未配置。因此本机没有可安全使用的临时 PostgreSQL/容器，本次没有运行上述真实 PG 用例，也没有连接汇丰服务器或其他共享库。第13项外部语料路径未提供，未读取或处理真实业务原件。

### 离线故障注入与结果

发现一个就绪门禁问题：启动恢复 hook 抛错时，lifespan 会保存 `startup_error`，但 `/api/v1/ready` 之前没有检查它；若数据库和 runtime 后续探针成功，可能错误返回 ready。现已让 ready 在该状态下 fail closed，并添加测试验证启动会调用恢复 hook、恢复失败后 ready 返回503且不继续调用资源探针。

另新增一个 SQLite 事务测试夹具，对 `PostgresEngine.process` 注入“首批向量已部分写入后Embedding失败”。验证失败文档仍不可检索，下一次处理尝试先删除残留片段，再发布唯一且完整的一代片段；该夹具只测试应用编排和状态门禁，不模拟 PostgreSQL、pgvector、向量供应商事务或真实崩溃恢复。目标数据库中的 `recover_interrupted()` SQL更新、进程被杀后的磁盘/向量一致性仍须隔离 PostgreSQL 故障演练。

本次验证：`python -m unittest discover -s tests -v` 211项（198通过、13跳过）；`python scripts/smoke-isolated-api.py` 通过（临时本机HTTP服务、无共享数据库/模型调用）；`python scripts/export-openapi.py --check` 通过；`python -m pip check` 通过。UI 源码未变，沿用前节21项 UI 测试与构建结果。本次未运行 Docker/Linux，也未调用真实模型、Embedding、reranker、MCP、外部语料或目标服务器。

部署文档静态版本核对：当前 `app/version.py` 与部署 README / Docker tag 均为服务0.5.1、API 1.3.1，版本号一致，没有版本过期。README 已补入目标机当前未部署证据、systemd 权限待核验项、占位 token 说明、本地可复现命令和13项 skip 的前置条件。服务端部署、身份权限、备份恢复与主站真实联调继续 **pending**。

## 9. 10月23日接口边界与并发隔离复验

发布候选版本更新为服务 `0.5.2`、HTTP 契约 `1.3.2`。`/answers`、`/answers/stream`、`/retrievals` 现在拒绝请求体中的未知字段并返回422，防止调用方误以为 `session_id`/`request_id` 会建立RAG会话或赋予身份。RAG仍无服务端会话存储，调用方每次显式传 `conversation`；迁移要求及assistant兼容核对已写入[优化规划](RAG模块优化规划.md)和[API契约](API_CONTRACT.md)。

已检查 `lfc-assistant` 调用适配和测试：当前调用只发送正式字段，契约门禁接受 `1.x >= 1.2.0`，因此无需改 assistant 分支。面向其他旧调用方，收到422时按 detail 移除未定义请求字段；需要请求关联 ID 的由调用方本身记录。接口变更摘要已发至 AI助手会话，供联调引用。

并发合成测试让两个 GraphRun 使用不同 query/conversation，同时取消其中一个；通过验证取消请求不发布结果、另一个请求只返回自己的状态且容量正确释放。测试没有使用真实数据库或模型。

本轮回归：`python -m unittest discover -s tests` 213项（200通过、13跳过、0失败）；OpenAPI `--check` 通过。13项跳过条件仍见第8节，真实 PostgreSQL、外部批准语料、汇丰服务器联调及真实业务金标仍为 **pending**。本轮只更新独立 `lfc-rag` 工作区，尚未提交或合并。

## 10. 10月23日 422 校验响应脱敏复验

审查发现 FastAPI 默认 `RequestValidationError` 响应可能包含 `input`，因此 `/answers` 等接口的额外字段或格式错误可能回显请求原文。现增加统一安全处理器，422 只返回每项的 `loc` 与 `category`，不含 `msg`、`input` 或 `ctx`；未知字段的任意键名统一替换为 `<unknown_field>`。三个问答/检索端点的 OpenAPI 422 schema 也显式引用同一 `RequestValidationResponse`，schema 仅定义 `loc/category`，并有测试对照 schema 与运行时字段。API 契约为服务 `0.5.3`、HTTP `1.3.3`，文档要求调用方按 OpenAPI 清理未定义字段。

新增敏感哨兵回归：提交超长 query、伪造会话值和恶意未知字段名，断言三者均不出现在响应体，且校验项只含 `loc/category`；同时断言 answers、answers/stream、retrievals 的 OpenAPI 422 响应引用脱敏模型。最终验证：`py_compile` 通过；定向契约测试4项通过；`python -m unittest discover -s tests` 214项（201通过、13跳过、0失败）；OpenAPI 快照重导出后 `--check` 通过；`pip check` 与 `git diff --check` 通过。13项跳过仍需隔离 PostgreSQL/外部语料。修复只在 `lfc-rag`，不会直接合并。

## 11. 10月23日隔离 PostgreSQL、语料与检索基线审计

资源盘点：工作区无 Docker/Podman/PostgreSQL 可执行文件或服务，`127.0.0.1:5432` 未监听；RAG_DATABASE_URL、数据库资源文件和 SSH tunnel 文件均未配置。RAG 目录只含 `knowledge-base/catalog.json` 和说明，没有 SAFE_MANIFEST 的11个批准资料文件；`BUSINESS_SOURCE_ROOT` 与 `HBCN_TEST_SOURCE_ROOT` 均不可用。因此本轮没有启用 skip 标记，也没有连接共享/生产数据库；12项 PostgreSQL、1项批准语料测试仍未实测。

新增 `.github/workflows/rag-ci.yml`：用一次性 PostgreSQL 16 容器运行完整后端套件并显式启用 12 项 PostgreSQL 集成。新增 `scripts/postgres_test_prereqs.py` 和 `scripts/run-postgres-tests.ps1`，本机入口拒绝远端、非 loopback、数据库名不等于 `hbcn_rag_test`、缺 CREATE 权限或非 PostgreSQL 16 的目标。前置脚本只检查并连接，不创建/删除数据库；测试只创建带随机名的 schema 并在 teardown 删除。已补 URL 白名单单元测试。该 CI workflow 尚未由 GitHub 实际执行；本机没有 PostgreSQL，不能据静态/合成测试称这12项已通过。

批准语料最小复现仍需授权方准备根目录：设置 `HBCN_TEST_SOURCE_ROOT` 后运行 `python -m unittest discover -s tests -p test_ragflow.py`；这仅验证 11 个 manifest 文件存在和范围，不做业务检索评测。当前检索质量程序要求逐题审核的固定 exact/general/translated 查询与证据分级；holdout 至少六类各20题是代表性下限检查，不等于统计功效。已核对 reranker 实验共用同一最多20候选集合，所以 Recall@20 不会因重排而改善，排序变化看 nDCG@10。真实候选召回、指标门槛、置信区间分析计划和业务基线均缺批准金标/冻结结果，不能宣称过线；需要业务/法律审核人先定义 relevance 等级、通过/非劣阈值、案件族隔离与 holdout 使用规则。评测 schema 的审核人字段是声明，不具备身份签名；受控数据环境的签名、访问审计仍待完成。

契约审查：1.3.3 是 API-only，无数据库迁移；回退到 1.3.2/0.5.2 会恢复默认 422 input 回显，因此旧代码不可直接重新对外服务。已在 API 契约与部署文档加入口限制、补等效脱敏/网关后才恢复的回退步骤。本轮检索基线审查未使用真实业务数据，也没有更改任何排序/召回参数。

本次续验使用项目 `.venv`（Python 3.13）：全量套件 **218项，205通过、13跳过、0失败**；新增数据库前置/模块契约定向测试8项通过。OpenAPI 快照按当前脱敏422契约重生成后 `--check` 通过，`pip check`、Python 编译、GitHub Actions YAML 解析、PowerShell 脚本语法和 `git diff --check` 均通过。13项仍因本机没有 PostgreSQL/DSN及外部批准语料而跳过；GitHub workflow 已配置但尚未实际运行，不能据此关闭这些验收缺口。
**复杂业务题仍未通过。** 当前presented_windows/batch_count只累计成功核对的批次，0不表示从未向模型提交原文；本次确有核对调用，但未取得可校验输出。源码可见runtime的空answer可能来自超时、执行失败或成功后无最终文本；该轮修复前RAG仅报通用空答。必须取得上游安全终止状态后再修改预算或接口，不能仅凭约49秒推断根因。本轮未改共享assistant-runtime或放松覆盖、引用、撤回检查。

## 7. 10月23日追加复审：运行时终止事件

以ceafa40为基线的本轮工作区适配，尚未提交/推送，不表示本机常驻或云端服务已更新。

对同一复杂题做一次只记录事件类别的真实诊断：初始化46.297秒另计；规划SDK调用47.672秒后收到明确runtime_timeout，随后assistant_result无answer，未进入召回。独立读取运行进程确认qwen3.8-flash、AI_REQUEST_TIMEOUT_MS=45000，与配置文件一致。本次有超时证据；前两次核对空答未采集终止事件，不能追溯认定为相同原因。未重启共享服务。

修复RAG吞掉原因的适配：识别既有协议的三种固定终止warning，映射安全中文提示；未知warning和异常对象不转发；终止失败后不接收矛盾的非空answer。规划失败经既有JSON 503/SSE error传递；核对失败仍是assessment_unavailable，不能报成“无资料”或宣告充分。HTTP路径、状态码、结构未变；错误文字不是新枚举。

验证：runtime专题7项通过（含真实SSE帧解析、空答/缺终态/矛盾答复、未知错误防泄露、JSON与SSE错误传播、核对失败）；取消专题9项通过。完整默认套件212项：199通过、13跳过，18.127秒；隔离HTTP启动、health/docs/OpenAPI和鉴权烟测通过。上述机制测试不证明复杂业务答案正确，也不替代独立预算实验。

### 独立预算实验：模型核对完成，输出预算仍阻断

原服务保持不动，临时实例使用相同SDK构建SHA256 `3b5d1df8e4a7fdd15c5064d8d6ab9229a84b981c35c89b73ba369549aee5d3e2`、相同qwen3.8-flash，独立token/回环随机端口/临时目录。runtime单次120秒，RAG单次150秒、总420秒；仍用原复杂题、top_k=8、相同索引和全部窗口，无资料写入。

| 操作 / 结果 | 真实观察 |
|---|---|
| 初始化 / 图内总时长 | 41.859秒 / 131.672秒，分列不混算 |
| 规划SDK / 召回节点跨度 | 15.500秒 / 35.485秒；4个查询 |
| 原文核对SDK | 72.672秒，非空结构化输出，未触及120秒上限 |
| 覆盖 | 20候选窗口全部核对，1批；input_complete与selection_checked均true |
| 交付 | **仍未通过**：evidence_budget / insufficient，返回8条部分原文；未生成最终答复 |
| 清理与原服务 | 临时进程停止、临时目录删除；事后独立核对原PID 73700、45秒预算、模型和构建hash均未变化 |

这次证明该实例在更长预算下可完成模型核对，不能证明120秒最优、前两次必为超时或业务答案正确。暴露新的可复现设计缺口：模型判断需要的完整证据超过8条，而增强接口top_k上限也为8，原“扩大top_k”提示在上限处不可执行。下一步应扩展可表达的输出预算并保持完整性约束，不能直接裁掉支撑材料后标充分；UI目前固定5，也要提供实际可操作的预算入口。该项尚未实现，记录到规划7.3。

公共摘要见[运行时诊断](docs/acceptance/2026-10-23-runtime-diagnostic.json)。原始隔离脚本一处元数据误在覆盖env后读取source_timeout_ms，显示120000；原始记录保留，公共摘要依据独立/proc取证修正为45000，并保留该说明。它不影响实际临时120秒/原服务45秒配置、SSE事件或计时。没有反复重跑来替换失败记录。

## 8. 10月23日追加复审：可选择完整证据预算

候选源码0.5.2、HTTP契约1.3.2，仅修改RAG模块。本轮没有切分支、提交、推送、主站改动或共享服务重启。目标仍active；其范围覆盖架构/规划/实际流程与验收，不能因本节机制测试通过提前关闭。

增强接口top_k从1—8扩宽到1—20，默认5和返回上限语义不变；capabilities新增可选max_enhanced_top_k，工作台按此生成合法整数选择，旧后端缺字段回退8。超预算仍保留缺口，不把裁剪集合标成充分。没有增加依赖、自动重试、自动扩预算或放松原文/引用/法规/撤回检查。OpenAPI实际差异仅AnswerRequest上限、能力新字段、服务版本三处，原有路径与响应主体不变。

| 本轮检查 | 实际结果 / 边界 |
|---|---|
| 后端完整默认套件 | 215项：202通过、13跳过，9.129秒；含新增3项完整集合/预算拒绝/能力与默认契约测试 |
| 前端完整套件 | 2文件23项通过，98.08秒；含20条请求与旧后端8条兼容 |
| 生产构建 | TypeScript与Vite通过；主bundle696.71KB仍有体积提示，不据此声称首屏性能达标 |
| OpenAPI与隔离HTTP启动 | 快照检查及实际启动、health/docs/鉴权烟测通过；没有真实依赖调用 |
| 构建页面+真实FastAPI | 浏览器烟测通过；实际抓取请求默认top_k5、选择后20，保留引用/取消/质量复核/撤回和移动布局检查；模型/DB为合成依赖 |

首轮InputNumber实现的2项前端测试失败：显示越界数值但仍保存旧值，选择更明确的既有Select后复测。首次Select测试找不到虚拟列表未渲染的20条选项；该列表至多20项，关闭虚拟化后完整23项通过。保留失败及修改依据，不把初次失败抹去。

浏览器首次新增步骤点击Select内部只读输入框，被显示当前值的span挡住而超时；改为点击用户可见的“5条”，未强制穿透、未改产品组件，整条浏览器烟测复验通过。

### 原复杂题的真实HTTP复验：仍未通过

真实回环HTTP服务、鉴权、LangGraph、qwen3.8-flash、Embedding和PG；top_k20、runtime120秒、RAG单次150秒/总420秒。沿用当前索引，未写资料。为避免启动恢复影响现有任务，该只读诊断关闭lifespan，**不是重启恢复或云端RAG部署验收**。

第一次：初始化43.468秒另计，请求106.781秒；规划27.078秒返回非空但格式未通过，明确退回原问题；单路召回14.375秒，核对60.281秒也返回非空但结构未通过。HTTP200 / invalid_assessment / insufficient / 0来源，无最终答复。临时HTTP与远端runtime已停止、临时目录删除，原共享服务PID不变。

这个结果说明接口可接受20，但不能证明真实模型会稳定遵守结构，也不能证明20条足够或业务答案正确。追加一次相同配置的安全诊断，只记录字段类型/数量、结构错误类型和耗时，不记录正文、密钥、未知字段名或原文片段；不改共享模型/运行时，不用宽松提取、静默修复或额外模型重试掩盖结构错误。

第二次诊断：初始化46.000秒另计，请求143.907秒。规划31.421秒、原文核对65.015秒，均通过JSON与严格schema校验；20窗口/1批完整核对，选出12条相关原文。模型报告仍缺依据，补查一轮未发现新证据，最终no_new_evidence / insufficient / 12条来源，而非输出上限阻断。首尾两条reader返回200且窗口确属存储父原文；未逐条检查全部12条，也未生成最终答复。临时实例与目录均确认清理。

这次验证了超过8条原文的真实交付，但**不是复杂题答案通过**。缺口/版本冲突是模型报告，尚未经业务人逐条确认；不能据此断言法规实际缺失或适用。两次重新规划，候选未冻结，不据106.8与143.9秒评判性能变化。第二次结构合法也没有定位第一次格式异常的具体原因，不再为“刷一次成功”重跑。真实结构遵循与语料/适用范围分别列下一项验收缺口。[无正文机器摘要](docs/acceptance/2026-10-23-evidence-budget.json)。

## 9. 10月23日追加复审：真实混合召回与部署回填

本轮仍在lfc工作区，无切分支、提交或推送；只改RAG模块和文档。源码仍0.5.2 / HTTP契约1.3.2，未修改HTTP请求/响应，也未重启共享服务或把当前模式配置切到hybrid。

### 两个库必须分清

| schema | 实际状态 | 本轮词法派生变化 / 限制 |
|---|---|---|
| hbcn_rag（旧默认库） | 78个searchable当前模型片段；10个ready文档没有当前策略有效的质量报告 | 原CLI未明确指定目标，实际为此库建词法表/GIN并回填78；没有修改文档/向量/质量审批，现行检索质量门禁仍不允许直接交付这些旧资料 |
| hbcn_rag_release_v050（此前实际验收库） | 4个业务文档ready且质量检查有效；3个法规quality_review，3个合成样本withdrawn；62个原片段中59个searchable | 从无词法表到派生表/GIN存在、待回填0；没有批准法规或恢复撤回文档；未将当前服务切到hybrid |

旧CLI会初始化PostgresEngine，目标来自默认配置，可能创建源向量/HNSW。此次最初说明“只回填65个可检索片段”不正确：实际旧命令回填所有78，且旧库78均带searchable；它们是否真正可交付还受文档状态与质量报告控制，不能以searchable单列判断。这里保留实际变更与说明错误，不把两个库混写成已部署状态。

新增运维入口：`--status --schema 实际schema`只读已有表/GIN与当前模型待回填数；`--apply`必须显式给schema，并显示preflight后才写词法派生数据。缺目标、非法标识符在连接前拒绝；源表缺失报错，不初始化向量/Embedding、不创建空源表、不修改全局检索模式或schema配置。状态中的lexical_derivative_ready仅指词法派生完整，不含文档质量/模型/业务正确性。

真实CLI status在验收库显示62总片段/59searchable/pending0/GIN存在；显式apply前后均同值，新增0条，验证幂等入口。旧库只读status显示78/78/pending0，质量策略检查另外为0个有效ready文档；两者不矛盾。

### 同一份真实Embedding的通道对照

每题调用一次已配置Embedding，将同一向量提供给现有vector/hybrid路径；使用真实PG、FTS、RRF、生命周期/质量过滤。无LLM答复、无法宝或专用rerank。整个查询实验96.438秒（不含之前的初始化/首次回填）；这是机制诊断，不是稳定时延基准。

| 固定查询 / 范围 | vector条数 | hybrid条数 | 共同 / 仅vector / 仅hybrid |
|---|---:|---:|---|
| 英文 amount discrepancy / business_rules | 20 | 20 | 13 / 7 / 7 |
| 中文支付指令5000 USD金额不符 / business_rules | 18 | 20 | 15 / 3 / 5 |
| 中文法规文号与生效日期 / law | 0 | 0 | 0 / 0 / 0 |
| 英文overseas loan policy / law | 0 | 0 | 0 / 0 / 0 |

业务题均有只被词法通道召回的片段进入最终集合，hybrid的similarity均为null，保留各通道类型和排名；不直接相加FTS/余弦分数。法规零返回只说明**本验收库没有已发布可用法规**，不能说法规不存在或跨语言能力失效。没有人工相关性标签，不能把新增7/5条当质量提升，也不能忽略被替换的7/3条。没有冻结独立语料版本或业务金标，不计算Recall/nDCG，不计最终答案通过。

[无正文机器摘要](docs/acceptance/2026-10-23-hybrid-live.json)。首个诊断脚本在回填后误读不存在的HTTPReranker.configured而失败，尚未执行查询；改为检查配置后仅重跑诊断，第二次回填0。原始日志保留。一个原始汇总字段实际只检查通道trace却命名成分数校验，公共摘要已去掉并说明；真正分数检查为每项all_scores_unmixed，不改动计数和结果排名。

### 本轮验证与后续

默认后端219项：206通过、13跳过，8.818秒；含新增4项CLI目标/只读/缺源/显式执行测试。OpenAPI快照与隔离HTTP启动烟测通过。UI本轮无变更，沿用第8节验证，不重复计通过。

独立PG基线3项通过（128.230秒）；添加真实状态计数断言后一次失败（93.820秒）：把待回填=1断言放在仅删除GIN的步骤，实际上tokenizer尚未变旧。修正为GIN缺失时pending=0，真正设置obsolete后pending=1；修改后3项全部通过（165.815秒），包括真实缺表/缺GIN/旧版本计数及过滤、回填、FK检查。失败与通过测试的随机schema均在finally清理，没有更改正式资料。最后只修正opt-in测试断言，未重复默认全套；默认219项结果对应相同产品代码。

下一步先治理真实语料与质量流程，再在独立、有业务标注的语料上比较hybrid/rerank；专用rerank资源未配置、法宝与外层AI/云部署未验收。仍不能关闭整体goal或宣称已上线。

## 10. 10月23日追加复审：五种格式与中文扫描入库

本轮按规划7.6运行当前0.5.2 / 契约1.3.2源码。使用随机独立PG schema、独立原件目录、回环临时HTTP服务和只授予project_design范围的临时测试reviewer；没有复用或重启8012服务，没有修改共享模式配置。实际应用运行在本机Windows，连接现有真实PostgreSQL与模型服务；不是汇丰服务器应用部署验收。

### 固定场景及结果

每份样本有独立标记、5000 USD与500 CNY、2026-10-23及否定指令，明确标识虚构、不构成银行制度或法律意见。四份样本使用中文；原生PDF使用英文，两页扫描PDF使用中文。PDF先用Poppler渲染检查，扫描PDF确认没有可直接抽取的原生文本。没有上传真实客户资料，也没有批准用户真实法规文件。

| 场景 | 提取结果 / 初次状态 | 实际Embedding后片段 / 查询条数 | 全流程 |
|---|---|---:|---|
| UTF-8 TXT | text_decode，1单元，直接ready | 1 / 1 | 通过 |
| DOCX（段落+表格） | docx_native，1单元，直接ready | 1 / 1 | 通过 |
| XLSX（双工作表、无公式） | xlsx_cell_values，2单元，直接ready；工作表名称保留 | 2 / 2 | 通过 |
| 原生文字PDF（无图片） | native_pdf，1页，直接ready | 1 / 1 | 通过 |
| 中文纯扫描PDF | vision_ocr，2页，先quality_review、0片段、0召回；对照批准后ready | 2 / 2 | 通过 |

五份提取结果均与预先生成的原稿逐单元一致（仅忽略空白）；金额、币种、日期、标记与否定指令保留，原件下载SHA256一致。中文OCR本次实际使用qwen3.8-flash视觉路径，两页都一致；这不是独立业务OCR准确率，也不代表复杂扫描件或PaddleOCR服务已验收。Embedding使用qwen3.7-text-embedding-flash / 1024维，未替换成假向量。

测试实例真正启用hybrid：在自己的空向量表上建立词法派生索引，入库时同步写入，再调用HTTP query。五份均返回本份资料的证据，均有lexical通道记录，合并后的score为null；没有把RRF当相似度或批准概率。每份reader返回200；本轮没有新增逐片段位置/短引的穷尽检查，也没有调用Agentic答复、法宝或专用reranker。

每份完成后立即通过HTTP撤回：状态withdrawn，source和content均404，再次真实混合查询均0。所有样本最终撤回；自有HTTP服务停止、端口关闭、随机schema删除后确认不存在，临时主体注册表已删除。独立核对原8012监听仍为PID10000。样本/原稿快照仅留在本机忽略目录，不混入现有知识库；公开[机器摘要](docs/acceptance/2026-10-23-native-cn-ingestion.json)仅保留摘要、状态、计数和时间，不含业务正文或凭证。

### 时延与复审边界

| 格式 | 上传至首次稳定状态观测 | 直到撤回及零召回检查的单场景总耗时 |
|---|---:|---:|
| TXT | ready 34.641秒 | 82.329秒 |
| DOCX | ready 29.828秒 | 79.000秒 |
| XLSX | ready 32.671秒 | 81.765秒 |
| 原生PDF | ready 29.875秒 | 78.110秒 |
| 中文扫描PDF | 待复核32.609秒；批准后ready观测为累计84.812秒 | 129.390秒 |

初始化63.468秒另计；全部运行、检查和清理共536.953秒。扫描件累计ready时间包含测试原稿对照、原件下载、待复核零召回查询、审批及后续Embedding，不是OCR或Embedding单独耗时。摘要另保留初次阶段事件间隔，这些也含数据库写入/网络，不能直接归因供应商延迟。每种只跑一份，不构成性能基准；本轮没有为追求低延迟删复核或换模型。

五个场景首次实际运行均通过，没有修改产品逻辑以制造成功。普通原生文件可以直接机械检查后Embedding；本次中文扫描识别虽正确，现行策略仍要求原文对照，正好体现架构中的两条路径。只对已知虚构测试原稿作程序比较与测试主体审批，不能当成生产自动审批方案或代替真实审核人。

本轮只更新架构/规划/报告与验收摘要，没有产品代码或UI改动，因此不重跑或重复计算第9节默认后端219项及第8节UI结果。复杂布局、公式/图片/页眉页脚、长文OCR、真实法规和故意错误业务资料仍需独立场景与人工标签。下一步优先补这些语料边界及模型结构稳定性，再做Agentic+hybrid/专用重排、外层AI与服务器验收；整体goal保持active。本轮没有切分支、提交、推送或操作main。

## 11. 10月23日追加复审：Office漏报修复与质量v2

候选源码0.5.3 / HTTP1.3.2 / document-quality-v2；仍是lfc未提交工作区。先按规划7.7生成可复现的边界文件，以现有代码直接解析，发现四个实际漏报，然后修复并复验；不是为了增加验证轮数重复简单文件。未修改队友模块、没有切分支/提交/推送/操作main。

### 先保留失败，再判断修复是否有效

| 样本 | 0.5.2实际失败/基线 | 0.5.3结果 |
|---|---|---|
| Word页眉表格 | 限制文字漏掉，却mechanically_checked | 活动页眉表格文字可提取，按节/页眉区域标注 |
| Word正文嵌套表格 | 嵌套禁止事项漏掉，却mechanically_checked | 通过现有库递归保留正文顺序与内表文字 |
| Word页脚图片 | 图片未转录，却无风险提示 | quality_review / embedded_images_not_transcribed |
| Excel图片 | read-only漏掉图片，却无风险提示 | quality_review / spreadsheet_objects_not_transcribed |
| Excel无缓存公式 | 基线已有正确风险提示 | 保持quality_review / formula_values_missing |

另外覆盖首/偶数页页眉启用条件、跨节继承、文本框/内容控件/修订风险、公式缓存与字面等号字符串。公式缓存可以提取保存值，但标formula_cached_values_unverified，不冒充已重新计算；没有添加公式执行器。Word页码仍为null，以节/区域定位，不伪造实际渲染页数。

选型和官方资料见规划7.7：复用python-docx1.2.0公开的有序内容遍历、openpyxl既有单元格读取，只做模块业务适配。图片/文本框等未覆盖区域明确提示而不补写内容；Docling服务化/完整视觉解析只是待业务样本比较的候选，没有安装或假装已接入。长扫描、手写、复杂跨页表格仍未验收，本轮没有为简单扫描再调用OCR模型。

### 版本与旧资料处理

新覆盖规则不能由旧v1报告证明。候选过滤和ready检查使用document-quality-v2；旧报告在管理响应中为review_status=recheck_required，页面解释须先重解析，不能直接批准。批准记录同时检查报告/审批策略及三个摘要。独立PG验证旧策略ready不交付、恢复当前测试报告后可通过SQL门禁、旧待复核报告审批409；这不是对现有语料批量盖章。

末次复审发现失败重试原来只凭存在quality_approval就复用解析，旧审批可能把旧提取文本带入新策略。改为仅复用与当前策略、原件及报告摘要匹配的已审批快照；旧审批走实际重解析，新风险仍停待复核。重解析后不重放旧批准。当前有效审批仍复用原文复核过的快照，重新计算报告后继续校验，避免无理由重复OCR。

HTTP契约仍1.3.2，quality.review_status是可扩展字符串；本轮OpenAPI变化只有服务info.version，前次1—20预算变更仍保留。部署文档已注明一致备份、独立目标副本重解析/实际Embedding/必要审批、真实回归后切换。没有批量改写现有库，没有重启共享8012；旧0.5.2验收库的59个searchable业务片段是历史物理状态，不能拿来证明新策略下已可用。候选升级需要迁移，不能直接覆盖发布或只把报告版本改为v2。

### 实际链路与分层测试

用一份虚构中文Word包含正文、嵌套禁止事项、仅在页眉出现的限制和仅在页脚出现的费用条件，保存预期文本后上传到当前源码的独立回环HTTP服务。真实PG/Embedding模型与既有配置不变，仅自己的随机schema启用hybrid。结果：3个解析单元与预期一致（只忽略空白），金额5000 USD、费用500 CNY、日期、否定词和原件SHA均保留；ready为3片段，查询返回3条且**页眉、嵌套、页脚的预期新增内容全部出现在证据里**。词法通道存在，合并score为null；reader200，撤回后source/content404、混合再查0。

上传至ready首次观测48.265秒；单场景包含原件/解析检查、查询/撤回等98.968秒；初始化64.719秒另计，整次含清理178.687秒。运行与PG专题部分并发，只有一份样本，不据此评判性能提升。自有服务已停止、随机schema确认删除、临时主体注册表删除；原8012仍PID10000。原稿与完整诊断在本机Git忽略目录，公开[机器摘要](docs/acceptance/2026-10-23-office-coverage.json)无正文与凭证。

| 层级 | 最终结果 | 证明范围 |
|---|---|---|
| 后端默认完整套件 | 227项：212通过、15跳过，8.602秒 | 包含12项文档质量测试；真实PG等opt-in仍跳过，不能记通过 |
| 独立真实PG质量专题 | 6项通过，388.611秒 | 实际PG过滤/审批/版本/撤回；提取与向量为合成fixture，不是此套件真实Embedding |
| 末次审批复用修复PG复验 | 3项通过，198.368秒 | 新增旧批准重试、已有当前批准不重复OCR及解析变化失效；与上行重叠2项，不计9个独立用例 |
| UI | 3文件25项，97.28秒 | 风险说明、旧报告提示、不提供旧版本批准，及原有交互回归 |
| 类型/构建 | TypeScript通过；Vite17.13秒通过 | bundle约697.66KB，仍有大chunk提示，不是性能/无障碍验收 |
| 浏览器 + FastAPI | 通过 | 当前构建Cookie/SSE、原文、错误/取消、上传/轮询/复核/拒绝/重检/撤回及移动布局；依赖为合成，不含真实模型/PG |
| OpenAPI / 独立HTTP启动 | 通过 | 快照与health/docs/契约/鉴权；无共享DB/模型调用 |
| 实际复杂Word链路 | 通过，3单元/3片段/3条证据 | 本机应用、真实Embedding/PG/hybrid；无Agentic答复/法宝/专用重排 |

第一次默认套件226项（212通过、14跳过）11.446秒；补旧报告状态与报告策略匹配后同计数14.671秒；修复旧批准重试并补一项PG用例后，才运行上表最终完整套件，不能相加计数。第一次UI24项99.69秒，补旧报告提示测试后最终25项；均无失败。五个边界样本的首轮漏报作为产品失败保留，不能因机制测试绿就删掉。后端、UI、PG、真实链路各有独立范围，不能加总成业务准确率。

6项PG全专题、UI/浏览器和复杂Word实际链路运行在末次审批复用修复之前；该修复只改变审批快照选择，之后重跑完整默认套件及上述3项实际PG相关场景。没有把之前的6项写成最终源码完整7项重跑，也没有为不经过审批分支的原生Word重复调用真实Embedding。

复审结论：此次修复让可读取的Office文字真正进入索引，并使部分未转录区域不再误放行；仍不是完整Office视觉解析。下一步优先冻结复杂业务输入并定位模型结构可靠性，治理授权业务语料和v2迁移，再验Agentic+hybrid/专用重排及外层AI/服务器；长页OCR和真实业务标签继续列缺口。整体goal保持active，未宣称上线。

## 12. 10月23日追加复审：v2资料副本与批量导入

对照规划7.8/S15，把“旧资料需要迁移”落实为独立持久副本预演。候选仍0.5.3 / HTTP1.3.2，当前lfc工作区未提交/推送；没有修改队友模块或操作main。

### 实际原件与当前可用范围

只读清点hbcn_rag_release_v050现有10行：4份业务规范、3份公开法规和3份已撤回合成资料。前7份原件SHA全部匹配；只重新提交这7份，未复制撤回资料、旧向量、解析、报告或审批。目标hbcn_rag_release_v053与data/release-v053-preview/store独立保存，未切换现有8012。

| 资料 | v2实际结果 | 检索范围 |
|---|---|---|
| 贷款文件比对要求V2 Excel | ready，18片段 | 可混合检索 |
| 贷款用途常见描述Excel | ready，18片段 | 可混合检索 |
| 贷款文件比对要求Excel | ready，12片段 | 可混合检索 |
| FOL贷款用途Word | quality_review，0片段 | 页脚文本框仍未完整转录，不发布 |
| 2017政策问答PDF | quality_review，0片段 | 实际OCR后需原文对照，不自动批准 |
| 2022与2026境外贷款通知PDF | 各quality_review，0片段 | 原生文字存在但图像/OCR层未核验，不自动批准 |

FOL定位到6个页脚文本框XML区域，每处10个文字字符未进入原生输出；包内word/media、binData、imagedata、blip均为0。当前embedded_images_not_transcribed提示来自宽泛图形标签，不能据此称它一定有扫描图片，风险描述有待细化；文本框缺失本身确实存在，不能因此直接放行。本轮未改这个解析策略，也没有为凑4份ready批准真实Word。

实际走HTTP、原有Embedding模型和PG/hybrid：新报告均v2、原件接口SHA匹配、3份ready可读原文，4份待复核无片段且未出现在结果。整次572.375秒（含初始化79.016秒及清理），无吞吐/性能提升结论。结束临时HTTP后独立读取PG仍为7文档、3ready、4待复核、48searchable向量/48对应词法行；无审批记录，源库完整元数据与原件SHA复核均未变。目标保留，未复制到Git或云服务器。

| 固定查询 | 范围 | 返回 / 不同来源 | 秒 |
|---|---|---|---|
| 贷款用途 金额 币种 不一致 | business_rules | 20 / 3 | 20.047 |
| working capital loan purpose supporting documents | business_rules | 20 / 3 | 18.953 |
| 境外贷款 法规 | law | 0 / 0 | 15.313 |
| overseas loan policy | law | 0 / 0 | 15.671 |

归并score为null，没有把不同分数混加；法规0是隔离待核验资料的结果，不能说全库没下载法规。查询没有独立人工相关性标签，不给Recall/nDCG、答案正确率或重排收益。没有做Agentic答案、法宝或专用重排调用。

### 修复批量流程，保留不确定性

原脚本只识别ready/failed，待复核会空等600秒，中断前没有进度报告。现通过原有HTTPX适配修复：执行显式指定目标；报告不覆盖旧运行；上传前保存submission_unknown/SHA，拿到ID即保存；待复核/隔离/失败/撤回及时记录并继续；任何未ready整体非零退出。HTTP错误、未知状态、摘要不符或轮询超时保存安全异常类型/已知ID后停止，不自动重传/审批。HTTP响应丢失不能被写成确定未提交。

9项专项通过0.551秒，覆盖预览不联网、执行目标/旧报告保护、各停止状态、轮询期限、已知ID故障、上传结果未知与不重传、原件摘要不符、未就绪CLI非成功。最终完整默认236项：221通过、15跳过，8.145秒；首次修复后235项220通过/15跳过15.505秒，末次补响应丢失场景后才重跑，不相加。OpenAPI与隔离HTTP启动通过，HTTP字段/版本未变；仅脚本/文档变化，本轮未重跑UI套件，不沿用其旧成绩宣称本轮重验。

实际资料批量在末次上传前checkpoint修复前启动；成功/待复核路径已实跑，新增传输异常分支在最终HTTPX故障测试中验证，未为此重复产生整批Embedding费用。正式白名单CLI仍固定4业务+2法规；本次预演通过同一ingest_selected适配，由已有验收库的明确7项原件快照选入，未扩大生产默认扫描范围。

### 就绪与交接边界

初次副本ready为503：DB/pgvector/hybrid/v2门禁正常、unverified_ready_documents=0，但sdk_runtime不可达。独立探针证实候选继承的本机8090端口无监听，本地凭证直接经临时隧道访问远端得到401；同期共享8012为200/SDK ready/质量v1，不能将候选错误配置归咎远端宕机或模型超时。现有服务连接由原验收助手从已授权的服务端资源提供，后续临时就绪复验单独记录。

复验沿用已有验收助手的授权连接方式，仅在内存加载既有服务端配置，经独立SSH隧道连接运行中的runtime，再临时启动同一v2副本（无批量重入库）。70.875秒完成：远端readyz为200/status ready/configured true/protocol2；候选ready为200/hybrid/v2/unverified_ready_documents=0/sdk_runtime ready。临时进程与隧道已关闭，独立进程/端口检查没有残留，共享8012仍原PID10000。没有写回远端、本地密钥文件或共用配置；没有模型推理、Agentic质量或云端发布结论。私有target-settings.env只含目标schema/原件目录/模式，启动仍须部署方提供正确runtime URL/凭证。

公开[机器摘要](docs/acceptance/2026-10-23-v2-corpus-preview.json)保留原件版本、状态、查询计数、失败/修正后就绪、测试范围与清理结果，不含正文或密钥。新副本**流程预演通过、资料仅3/7就绪**；完整FOL与法规放行、真实业务答案和正式发布门槛仍未通过。

预演不是备份恢复，逐文件复制不能代替数据库与原件一致快照、撤回同步或云端恢复演练。私有映射/原件/非密钥目标配置留在Git忽略目录；公开机器摘要不含正文和凭证。后续优先完整处理FOL页脚文本框与法规原文，配置持久可用的runtime入口，再验模型结构可靠性、Agentic+hybrid/重排和外层AI/服务器。整体goal继续active，未宣称全量资料或生产就绪。

## 13. 10月23日追加复审：Agentic结构输出真实失败定位

对照规划7.9，在现有v2副本做一次真实HTTP /answers请求：支付指令与借款合约的贷款金额不一致，应如何处理。仅business_rules/knowledge_base/reference，hybrid、top_k20；真实PG、Embedding、qwen3.8-flash和独立runtime，未修改文档、审批或共享服务。候选仍0.5.3 / HTTP1.3.2，工作区未发布。

| 阶段 | 实测 | 结论 |
|---|---|---|
| 初始化 | 48.218秒 | 自有HTTP和临时runtime；lifespan关闭，不是重启恢复测试 |
| 规划 | 15.468秒，返回682字符业务说明 | 不是JSON；可见回退原始问题，未采用模型建议作规则 |
| 检索 | 23.141秒，含一次生命周期SQL | 已有20条原文交给核对，不能称知识库没有候选 |
| 另外两次生命周期SQL | 2.359、2.360秒 | 原文状态检查；不与检索内SQL耗时重复累加 |
| 原文核对 | 72.047秒，返回2441字符业务说明 | 不是JSON，停止invalid_assessment；未进入schema或选择编号校验 |
| 请求结果 | HTTP200，115.515秒 | grounding=insufficient，input_complete/selection_checked均false，sources=0，answer_verification=not_run；未生成业务结论 |

两次调用均收到非空最终返回，没有运行时timeout警告；本次故障不是“没有回答”，也没有证据归因网络。冻结的原始返回再次离线解析均为JSONDecodeError；没有从说明中提取JSON、让模型修复、放松校验或重复同题计费。原文与原始返回仅在受控Git忽略目录；公开[机器摘要](docs/acceptance/2026-10-23-agentic-v053-structured-output.json)含阶段、耗时、错误类型、哈希及边界，不含业务正文或凭证。

本地runtime代码将RAG instructions放进普通聊天提示，既有system要求面向人的审核辅助答复，未透传原生JSON Schema。该角色是可能原因，不能由一次运行认定为唯一原因；远端构建SHA单独记录，不声称本地源码SHA等于云端构建SHA。官方当前SDK页的包为@opencode-ai/sdk，仓库锁定@opencode/sdk2.0.32，不能直接照搬format参数。架构图明确文本可达与结构能力待联调的区别；[接入文档第6节](INTEGRATION.md#6-模型-runtime-交接独立机器适配候选)给出plan/assessment/draft/verification阶段、现有模型、必要确定性检查、错误/重试/预算/取消要求和验收顺序。它是交接提案，本轮没有修改队友runtime代码或宣称新接口可用。

新增回归一项含四个子场景：合成业务说明与夹带JSON说明，对answers/retrievals均拒绝作为核对结果；规划仅回退原问题，模型共两次调用，不补查或生成草稿，不将故障写成知识库空。首轮测试误用positional检查实际keyword参数，四子场景均报测试IndexError；纠正断言后完整默认237项222通过/15跳过，12.358秒。OpenAPI快照及隔离HTTP启动/鉴权通过；UI无改动未重跑，不计为本轮真实UI验收。产品推理逻辑保持原样，测试通过只证明失败处理机制，**不代表Agentic答复通过**。

自有HTTP、临时远端runtime/目录、SSH隧道均关闭；远端共享源PID不变，独立本地检查无诊断Python残留，共享8012仍PID10000。未改main、未提交/推送。后续先落实结构化执行依赖并冻结业务原文复验；依赖不变时不反复调用同题。FOL/法规待复核、真实金标、法宝/专用重排/主站和服务器继续列未完成，goal保持active。

## 14. 10月23日追加复审：Word文本框候选与真实FOL重检

按规划7.10，先本地比较，再实施0.5.4候选。HTTP仍1.3.2、质量v2放行标准未降低；工作区未提交/推送，不改main、队友代码或共享8012。Mammoth1.13.0与docx2python3.7.1仅先装Git忽略目录评估，使用两份固定合成DOCX和同一FOL原件。

| 固定样本 | 原python-docx适配 | Mammoth整篇raw_text | docx2python整篇text |
|---|---|---|---|
| 活动区域、嵌套表格 | 活动页眉页脚与表格保留，排除未启用区域 | 活动页眉页脚漏掉 | 未启用的首页/偶数页也混入 |
| 互异现代/旧兼容文本框 | 两分支均漏 | 只取旧Fallback，页脚框仍漏 | 两分支都取，同文页脚重复 |
| 同一真实FOL | 原输出3547字符，页脚保密标记0次 | 3586字符，标记0次 | 3844字符，标记9次 |

这些是特定样本事实，不是通用准确率或性能排名。解析器整篇输出都不能直接替换；对单个原生txbxContent，docx2python公开File.get_text(root=…)/flatten_text实测正确取得各自10字符标记。选用此补充接口，保留python-docx活动区域和正文表格顺序，不自建版面引擎。新增生产依赖docx2python3.7.1、paragraphs1.0.1，固定原有lxml6.1.3；MIT/BSD/PSF等许可与部署notice要求记录在规划和部署文档，pip check通过。没有把评估vendor路径加入运行配置。

每个活动区域文本框作为独立候选单元：page=null、节/区域、part、序号、Choice/Fallback与原件元素路径。未启用页眉页脚不纳入；互异兼容分支不擅自裁决或全文去重，文档仍quality_review。风险区分真正图像引用与未转录图形；UI说明“文本框文字/兼容分支/布局待核验”，不把补出文字当完整识别。空框可见、文本及单元有上限；先用既有禁用实体的XML解析器检查整个包，拒绝DTD，再交成熟库取单框文本，不执行外部链接/对象。

### 固定场景与真实流程

4项新解析测试覆盖互异Choice/Fallback与位置、活动/非活动区域、仅含文本框文档、框内嵌套表格/金额币种否定词、空框、文本预算，以及正文/关系文件DTD拒绝。原图片风险、页眉页脚、内容控件/修订、缓存公式等一起跑解析专题16项，1.802秒通过。

在原独立v2副本hbcn_rag_release_v053临时启动候选0.5.4，沿用本机原件目录，只对原quality_review的FOL发送一次授权quality-recheck，202，处理15.031秒；初始化45.688秒，整次含失败断言与清理65.719秒。错误审核key拒绝断言已通过，具体401/403未保存，不虚构状态码。Embedding方法加禁止调用守卫，记录调用0次，没有模型/OCR或批准请求。

首次脚本期待6框，实际2框而报AssertionError；重检此前已完成，不能说产品重检失败或重新跑一遍求绿。检查原件确认1节，first/even页脚均未启用，默认part是word/footer2.xml；6个包节点中仅2个为活动页脚现代/兼容表示，其他4个理应排除。未改产品逻辑，以独立只读HTTP再验原件与quality接口，56.172秒完成：

| 检查 | 真实结果 |
|---|---|
| 原件/source与quality | 均200；原件SHA与重检前相同 |
| 解析单元 | 1→3；正文1单元加默认页脚Choice/Fallback各1，文字均与原生节点完全一致 |
| 定位与边界 | footer2、对应区域与兼容标签；不虚构页码，不纳入未启用footer1/3 |
| 版本与状态 | parsed/report摘要变化；quality_review、0片段、无审批 |
| 库内可见范围 | FOL实际向量行0，全部searchable仍48；没有新增发布 |
| 其他资料 | 7份原件版本、状态、片段数与历史导入记录相同；只读验证前后完整公开行一致 |
| 清理 | 两次临时HTTP均停、临时主体删除；独立进程检查无残留，共享8012仍PID10000 |

真实FOL候选并未Embedding，不把此前合成复杂Word的Embedding成功挪作本轮成功；也未做视觉布局完整性或人工源文审批。原件和原始解析留受控Git忽略目录，公开[机器摘要](docs/acceptance/2026-10-23-docx-textboxes.json)只有计数、哈希、版本、比较和测试边界。历史报告保留其当时事实，v2副本名称不因候选版本升级而改名或重建。

### 最终检查与剩余门槛

默认完整241项：226通过、15跳过，27.413秒；UI3文件25项通过106.89秒，TypeScript及Vite构建通过（JS697.78KB，存在bundle体积提示，无性能/首屏结论）。OpenAPI首次检查因info.version更新失败，确认唯一差异0.5.3→0.5.4后导出再check通过，HTTP字段与1.3.2契约未变；pip check、隔离HTTP启动/鉴权通过。不将模拟依赖烟测当成真实业务。

本轮让复核者能看到此前漏掉的活动页脚原文，解决了一个已证实的解析缺口；没有解决兼容分支可见性、全部Office视觉布局、FOL人工核对、法规放行或Agentic结构输出。完整上传→批准→Embedding场景此前有合成样本证据，本轮未审批真实FOL；独立业务金标、专用重排、法宝/主站/服务器联合验收仍缺。goal保持active，后续按这些门槛推进，不继续堆叠同类细节测试宣称成熟。

## 15. 10月23日追加复审：RAG专用结构化执行候选

按规划7.11，在RAG目录独立实现machine-runtime候选，未修改主站助手runtime。Python外部HTTP仍1.3.2、质量v2；服务源码后升0.5.5，以下前两次完整真实联调运行时仍0.5.4。默认text，显式structured与阶段/Schema摘要匹配才可用。工作区未发布、未提交/推送、未操作main；共享8012仍PID10000。

### 取证与实施

官方npm包SHA512校验、锁定SDK/plugin/core/schema/client2.0.32（MIT）。v1兼容定义有json_schema，新Prompt没有此字段；采用现有公开插件的受限结果工具。另固定Ajv8.17.1（MIT）与Bun1.4.3，所有构建资产/WASM随包。现SDK步骤上限1会在首次禁止工具，首次两个原型设置因此无效，保留22.411/35.225秒失败；纠正后同一20窗冻结Assessment53.038秒，1HTTP/1工具、严格结构合法、4个编号有效但sufficient=false。没有业务通过结论。

实现四阶段固定Schema、专用终态、一次模型请求、SDK不重试、禁止其他工具、并发隔离和取消清理。额外字段在SDK执行前会丢弃，已用原始工具JSON+Ajv+执行参数深比较补严，不静默丢字段。受控第二次context拦截导致SDK failed时，只有结果工具已成功、唯一、合法且计数匹配才可接受；无结果或其他failed一律拒绝。固定诊断元数据不含原文、模型正文或异常文本。

### 本地与真实结果分别记账

| 范围 | 实际结果 | 边界 |
|---|---|---|
| Python完整回归 | 247项，232通过/15跳过，8.320秒 | 机制与现有失败处理，不是业务准确率 |
| 适配器契约/真实SDK/HTTP | 首次组合14通过/0失败，92断言，29.55秒 | 模型端为本机合成传输，不代表供应商或业务通过 |
| 追加分片流与日志回归 | SDK专题8通过，50断言，5.36秒 | 中文分片参数保真、429不自动重发、安全日志无正文/凭证 |
| 类型与生产构建 | 通过；19.31MB JS及4份WASM | 未验Linux完整镜像或云端运维 |
| 首次完整真实问答 | plan19.016秒失败，外层HTTP非成功 | 上游状态当时未取证，不能猜网络原因 |
| 带固定诊断的完整问答 | plan39.125秒失败；一次模型请求/HTTP200，无结果参数 | 原文元数据前后相同；未进入检索、草稿或复核 |
| 单plan阶段隔离定位 | 52.454秒；一次模型HTTP200，event_stream原始参数JSON解析失败 | 仅诊断，未查库或调用Embedding，无业务答复 |

前两次完整联调采用同一v2目标schema、business_rules/reference/hybrid/top_k20、runtime120秒/RAG150秒/总420秒，lifespan关闭所以不算恢复测试。原计划第二题因首题失败未执行。Bearer错误401、ready200且摘要匹配、旧/runs404、未知stage422通过；ready不产生付费调用。第一次初始化前ResourceError无模型调用，稍后连接探针可达，未证明该次根因。

单阶段定位使用冻结plan输入与只在Git忽略目录构建的临时诊断包；异常/工具参数若保存仅在受控本机，不作为产品日志或公共文档。公开摘要仅记状态、计数、摘要、版本、时间和清理，详见[机器摘要](docs/acceptance/2026-10-23-machine-runtime.json)。不能凭HTTP200接受非法JSON，也不把严格拒绝当作已完成Agentic。

### 审核后的下一步

先定位非法参数的原始形态/供应商协议原因，依据证据修正；固定输入复验通过后再走真实四阶段与逐字引用。没有独立业务标签时不报告正确率；法规质量放行、真实金标、专用重排/法宝、主站/UI与云部署仍未验收。所有临时进程/目录/隧道清理结果逐次保留，共享源PID和构建未变。整体goal继续active，不靠重复调用或放宽门槛结项。

### 原生Schema复审与候选修正

官方百炼页面列Qwen3.8-Flash支持原生json_schema。额外右括号是原始参数错误：1970字符、首对象1969结束、尾随U+007D；离线首对象Schema合法只用于诊断，不曾作为修复后业务结果。工具选择与严格格式保证不同，改用显式json_schema优先，保留tools备选，不自动切换。SDK继续会话/流/中断；原生模式不暴露工具，固定response_format/strict=true，必须唯一完整JSON、自然成功、一次HTTP和Ajv/Python双检。

原生SDK专题初6项通过8.09秒；增加完整JSON却被length截断的边界后7项/32断言4.46秒通过，SDK自身拒绝截断终态，无须放宽或补修复。两机制组合21项/134断言27.69秒通过（该次HTTP仍工具模式）；将子进程HTTP改为原生后3项/21断言19.36秒通过，覆盖鉴权、schema、超限、并发、超时清理与恢复。类型检查通过。UI未变未重跑，沿用上轮记录不能算本轮UI验收。

原生模式实际完整联调已开始：同一v2业务副本/问题/预算，0.5.5，首个plan86.500秒、1086字符严格结构通过；首批20窗assessment28.796秒，选5条但sufficient=false。后续阶段与最终结果尚未返回，不提前宣称完整通过，也不把时延优化归因某单一变量。

### 原生Schema真实结果与最终审核

同一v2语料与固定请求：knowledge_base、business_rules、reference、hybrid、top_k20，runtime120秒/RAG150秒/总420秒。仅HTTP问答与原文读取，无入库/审批/撤回。初始化113.360秒，lifespan关闭，不算恢复测试。构建a03dfb72a171e4fb2a2c5453657f36b160d27a9126a7e1b561cb93dc054d5280与末次生产构建相同，无私有诊断注入；源码/HTTP版本0.5.5/1.3.2。

| 实际题 | 模型阶段与耗时（秒） | 最终结果 |
|---|---|---|
| 支付指令与借款合约金额不一致，应怎样处理？ | plan86.500；20窗assessment28.796与30.813 | HTTP200/219.422秒，2轮，round_budget/insufficient；完整展示/核对20窗但仍缺处理依据，未草稿/未复核，0来源/45字符缺依据提示。0来源的all([])=true没有原文核验意义，不能算引用通过 |
| 支付指令的金额大写应与哪个金额一致？ | plan32.656；20窗assessment9.438（选2）；draft5.812；verification24.360 | HTTP200/110.406秒，1轮，sufficient/cited，2来源/23字符答复，缺口与warnings均0；1段supported_by_model、1处精确短引，2个受鉴权原文窗口均匹配 |

七个阶段均严格结构合法，每阶段1个实际HTTP请求/HTTP200、1个完整原始JSON、0工具尝试/无重试、SDK自然execution.succeeded。没有从历史非法参数裁切或修复后放行；没有在原生模式失败时降级工具。引用逐字位置和来源摘要校验通过，模型支持判断仍可能错；不是独立业务金标准，不构成法律适用或放款批准。两个问题/返回不同，不能将与历史文本/工具模式的耗时作为单变量性能对照；尚需正式时延/质量/费用验收。

独立目标文档元数据前后相同，3份业务Excel ready/48片段、4份待复核不变，专用reranker disabled、仅知识库来源。临时HTTP、远端自有进程/目录、隧道已关闭，共享源PID与构建未变；本机共享8012仍PID10000，配置未切换。真实云环境临时运行的只是模型适配Bun包，不等于Python RAG、原件卷、数据库迁移、常驻服务或完整服务器已部署。

最终适配回归22项/137断言34.05秒，包含原生/工具机制、中文分片、长篇/多余花括号/额外字段/截断/供应商不支持、鉴权/超限/并发/超时清理/取消及恢复；模型传输是合成。类型检查与构建通过；Python本轮完整247项232通过/15跳过8.320秒，升版本后契约与结构专题8项0.207秒通过。OpenAPI首查因info.version失败，确认唯一差异0.5.4→0.5.5后导出/check通过，HTTP契约不变；隔离HTTP启动/docs/OpenAPI/鉴权、Schema导出一致、pip check通过。UI无代码变化未重跑，不把旧25项算作新验收。

后续转入真实语料质量处理、独立业务题集与部署交接。明确金额问题技术链路已通过，不再无差别重跑碰运气；未验收的业务与资源边界按规划7.12逐项推进。整体goal保持active，工作区未提交/推送，不操作main。

## 16. 10月23日追加复审：待复核原件与资料覆盖

本轮按7.12第1项先查资料，不重复计费问答。使用PDF技能，将已冻结的3份原件渲染成8张完整页图，逐页与当前解析对照；另核对FOL当前记录。SQL使用显式READ ONLY事务，未实例化会建表的DocumentStore。7份记录在取证前后完全相同，4份原件SHA全部匹配：仍3份ready/48片段，4份quality_review/0片段/无批准。

| 资料 | 实际看到的状态与覆盖 | 不能据此宣称 |
|---|---|---|
| 用户政策问答扫描PDF | 3页均无原生文本层，已有vision_ocr的578/560/236字符；已看全部页图并对照，正文段落可见，保留页码/标点差异 | 本次没有独立逐字人工金标，不能给OCR准确率或代签批准 |
| 2022年法规打印PDF | 3页原生文本1044/1357/522字符，与当前解析strip后完全一致；1/3页含网页图片。第3页有两个附件标题/链接，但此PDF没有附件正文或嵌入附件 | 文本层一致不等于原文完整；没有查遍其他下载目录，不能说本地完全没有附件 |
| 2026年法规打印PDF | 2页原生文本853/195字符，与当前解析完全一致；网页横幅/二维码/页脚等图片造成现有含图风险；第2页主要为网页相关链接与页脚 | 不能因图片出现断言正文未识别，也没有验证当前法规效力/具体适用性 |
| FOL Word | 当前3单元、0片段，原件/解析/报告摘要和待复核状态已冻结核对；活动区域/兼容分支的XML对照沿用第14节 | 本轮未渲染Word，不新增视觉完整性或人工批准结论 |

两份原生PDF共5页，NFKC会改变其中393个码位，包含康熙部首/兼容表示；此数是文本处理特征，不是393处识别错误。网页导航/页脚也保留在解析里，2022年第3页页脚排在条款前。词法分词已有NFKC，而Embedding与引用使用原解析；不能为了看起来整洁直接重写证据或重新索引。后续应固定样本验证独立检索表示与原文位置，不以模型认为相同替代逐字引用。

本轮修订规划7.12.1和架构说明：将图像风险解释、附件覆盖、网页噪声与兼容字处理列为待实现/待验证项；现有quality_review和三摘要批准不变。装饰图分类不能只按数量/面积或模型猜测自动放行；缺附件也不应让无需附件的正文参考被一概拒绝。AI本次读图是工程审核证据，不能冒充授权人的原文审批或业务金标。

公开[机器摘要](docs/acceptance/2026-10-23-pending-original-audit.json)只含计数/哈希/版本与边界，完整解析和渲染图留Git忽略目录，不复制客户正文到仓库。导出脚本首次误取quality而非quality_report导致KeyError，在写公共摘要前失败；改正字段后基于同一冻结快照导出，无新增数据库或模型调用。OCR/Embedding/模型/批准/发布请求均0；无代码/依赖/HTTP变更，未重跑产品完整测试套件，不沿用旧数字充作本轮通过。仅检查文档与摘要一致性；未提交/推送、未操作main、未切换共享服务。goal保持active，下一步按固定样本/授权依赖与部署交接推进，不无差别重复问答。

文档验收通过：三份Markdown本地链接与代码围栏、架构/规划首张Mermaid一致、摘要记录数/三摘要格式/5页原生文本一致性/393个归一码位/8页范围/零外部模型与发布调用，以及公共摘要无正文/链接/密钥字段。git diff --check无错误，分支仍lfc；这些是文档与取证一致性检查，不是新增产品或业务通过项。

## 17. 10月23日追加复审：Linux独立双服务与完整合成链路

按规划7.12.2补部署交接，不改Python/TypeScript业务逻辑、依赖版本、HTTP字段或质量门槛。新增机器服务systemd模板，Python模板补UMask与进程组清理；架构展开双进程、临时缓存和持久卷。仅RAG代码/构建资产与公开索引说明进入临时包，不含客户资料、个人.env或其他模块源码。生产模板使用具名hbcn-rag账号；实测采用systemd临时DynamicUser，不能声称已原样安装生产模板。

### 失败与修订均保留

| 尝试 | 实际失败 / 范围 | 修订与边界 |
|---|---|---|
| 首次Linux安装 | Python3.12.3没有ensurepip，25.176秒停止 | 未安装项目依赖/启动服务/调用模型；按PyPA支持流程在自有pipless venv引导固定pip26.2.2，不装全局Python包 |
| 首次引导装置 | tooling目录已存在，FileExistsError，31.950秒 | 测试装置mkdir修正，不称产品故障；无模型调用 |
| 完成Python安装后 | 依赖/pip check/Schema/OpenAPI通过，Bun启动写入返回EROFS；68.231秒 | 保留只读保护，把HOME/XDG/转译缓存定向服务RuntimeDirectory，显式no-install/no-env-file；该错误本身没有证明具体写入目的 |
| 禁止自动安装后 | 明确缺少Linux PTY原生包，47.919秒 | 按原bun.lock在目标平台frozen-lockfile/ignore-scripts安装；不改SDK删模块、不在运行时补装，前述失败均0模型阶段 |
| 下一次连接 | SSH建立前ResourceError，没有远端候选目录 | 记录连接失败；只读连接恢复后再做固定验收，不据此判断GitHub或产品故障 |

前述已创建的临时目录/服务/schema均核对清理、共享源PID与构建未变；连接前失败不虚构远端清理。官方get-pip脚本SHA256为f4448a01e3ab2914c65f4ca59d4cacba6b2dbde19a483fbac46587f8bbaff424；原锁内PTY Linux x64/glibc包0.2.0/MIT及SHA512与官方元数据一致。选择和来源见规划7.12.2，生产完整许可/资源签认仍由部署交接执行。

### 修订后的固定验收

Linux x86_64、Python3.12.3、Bun1.4.3、SDK/plugin2.0.32，qwen3.8-flash；独立随机端口/服务Token/全新schema/原件卷。机器120秒、RAG单次150秒/总420秒，structured+json_schema、hybrid、top_k5、仅知识库来源。临时两个服务均非root、NoNewPrivileges/PrivateTmp/ProtectHome/ProtectSystem=strict，代码只读；未改变共享配置或模型质量要求。

| 固定场景 | 真实结果 |
|---|---|
| 安装与契约 | 自有venv安装23.022秒、pip check通过；目标JS依赖安装18.018秒、bun.lock摘要不变；Python Schema/OpenAPI检查通过 |
| 机器与RAG就绪 | 四阶段摘要匹配、原生模式；RAG ready为hybrid/document-quality-v2、vector(1024)/pgvector0.8.0.2；无凭证均401 |
| 上传与入库 | 明确标为非银行规定的中英合成TXT，202→ready/1片段；真实Embedding；原件SHA一致，hybrid返回该片段 |
| Agentic问答 | SSE仅1个result/无error，34.609秒；1轮/sufficient/cited，1来源、1段答复、1处逐字短引，supported_by_model；受鉴权原文窗口匹配，5000/USD事实检查通过 |
| 四机器阶段 | plan/assessment/draft/verification各1个HTTP200、1个完整JSON、SDK自然成功；4阶段严格结构通过，0工具尝试/无重试。模型支持判断不等于独立业务正确性 |
| 正常服务重启 | Python PID变化；资料仍ready/1片段，原件SHA及混合查询命中保留 |
| 撤回 | HTTP200，原件/内容404，随后混合查询0证据 |
| UI范围 | /docs与/ui/ HTTP200；不是浏览器操作、真实用户/任务权限或主站联合验收 |
| 清理 | 自有双服务停止、唯一schema/状态卷/候选目录删除；原共享助手PID73700及构建摘要不变 |

29个固定检查全部通过；远端116.919秒包含该成功轮安装、验证及服务/schema清理，不含本地打包、日志下载及外层目录删除，不是问答时延或吞吐基准。构建仍a03dfb72a171e4fb2a2c5453657f36b160d27a9126a7e1b561cb93dc054d5280，未注入私有诊断改写。仅用一次付费完整问答，不为求绿重复模型结果；失败启动轮0模型阶段。完整日志、安装清单与合成响应在Git忽略目录，公开[机器摘要](docs/acceptance/2026-10-23-linux-native-deployment.json)仅保留版本/计数/哈希、固定诊断和限制，不导出原文或Secret。

### 本轮检查与后续门槛

本机机器生产构建、Schema/OpenAPI一致性、UI TypeScript/Vite通过（15.15秒、JS697.78KB，仍有>500KB提示）；文档链接/围栏与架构/规划首图一致，git diff --check通过。没有产品逻辑变化，未重跑既有完整Python/UI交互套件，不挪用历史247项或25项充作新增结果。依赖Python直接版本固定，传递包安装清单已保存，不称全依赖锁定。

本轮关闭一条独立Linux合成技术链路，不关闭真实法规当前版本审批、独立业务金标、复杂OCR/Office准确性、法宝/专用重排、主站JWT/任务权限/浏览器、多用户容量、常驻Secret轮转与一致备份恢复。正常重启持久化也不等于在途入库崩溃恢复。没有Docker/Podman，未构建镜像；没有注册常驻RAG单元或开放公网入口。本机共享8012未由本轮重启，v2真实业务资料未被本轮入库/审批/撤回。工作区仍lfc、未提交/推送、未操作main；goal保持active，下一步按规划收集独立业务标签、处理真实语料授权与部署同事的目标环境联合验收。

## 18. 10月23日追加复审：数据库与原件协调恢复

按规划7.12.3先查PostgreSQL官方备份/恢复能力和实际客户端资源，再实施模块只读核对入口[app/storage_audit.py](app/storage_audit.py)与[部署手册](deploy/BACKUP_RECOVERY.md)。工具不建表/目录、不发模型请求、不批准资料或开放入口；只读可重复读事务核对模块全表内容及列/约束/索引定义摘要，并绑定全部留存原件的SHA、大小、状态。活动入库、缺失/篡改/不安全原件均不能生成通过清单；清单和归档留在受控范围，不提交Git。

### 实际固定场景与结果

Linux x86_64/Python3.12.3、PostgreSQL服务及客户端16.15；官方APT包固定版本和SHA，仅解包自有临时前缀，没有全局安装。独立非root临时RAG服务使用全新schema/原件目录，准备两份合成TXT与一份无公式缓存XLSX，分别形成ready、withdrawn、quality_review各1份。TXT经真实Embedding共保留2条向量/2条词法记录，待复核0片段；没有真实法规审批或问答模型调用。

| 验收项 | 实际结果与边界 |
|---|---|
| 协调停写 | 自有服务退出、MainPID为0后生成清单、pg_dump custom归档及原件tar；未停止共享PG或其他服务 |
| 恢复目标 | 仅删除本轮预先确认不存在、随后自建的唯一schema；在同库同名空目标用pg_restore单事务恢复，无--clean；原件还原到另一全新目录 |
| 数据完整性 | documents 3行、向量2行、词法2行；三个表的行数/内容/定义摘要、3份原件与状态清单在恢复及重启后完全一致 |
| 故障拒绝 | 对恢复副本分别注入同大小原件篡改、原件缺失、指向目录外的符号链接；均返回失败/不匹配，恢复正确字节后清单重新一致 |
| 可用性与隔离 | 恢复后hybrid ready、无凭证401；仅ready命中、受鉴权原文窗口准确；待复核仍0片段不发布，已撤回原件/内容404且不命中 |
| 清理 | 自有服务、schema、原件/恢复状态及候选目录均清理；共享助手PID与构建摘要未变 |

30项固定检查全部通过，首次实际执行即通过；远端68.534秒含安装、验收与服务/schema清理，不含本地打包、下载及外层候选目录删除，不能作为RPO/RTO或性能指标。未重放第17节付费问答；本轮仅合成资料准备使用真实Embedding。备份前已有的撤回保持有效，不代表旧快照能知道备份之后的新撤回。

### 回归、证据与未闭合项

新增存储核对测试6项通过；完整Python回归253项中238通过、15跳过（15.068秒），OpenAPI一致性检查通过。独立Uvicorn启动、health/docs/OpenAPI、鉴权及来源/重排契约烟测通过，不触及共享数据库或模型。UI和机器服务本轮未变，未重跑其套件，不挪用历史结果作为新增测试。

公开[机器摘要](docs/acceptance/2026-10-23-coordinated-recovery.json)记录30项、版本、摘要、故障拒绝和清理。完整原始报告、工具安装日志与合成归档仅留Git忽略目录data/linux-backup-acceptance-20261023；公开摘要不含资料ID、正文、连接信息或Secret。当前storage_audit源码与云端验收打包摘要一致。

本轮关闭“自有写入者停止后、同库同名schema与原件协调恢复”的技术场景。正式跨机/在线/PITR、在途任务故障、多实例所有权、企业加密/保留/容量与RPO/RTO仍开放；正式角色、扩展、主体授权与外部库必须独立准备。恢复开放前还须对照最新权威记录协调备份后的撤回、质量审批和身份变更，当前由手册规定，不是自动撤回同步功能。真实业务金标、资料授权复核、主站用户/任务/浏览器与法宝/专用重排也未关闭。工作区仍lfc、未提交/推送/切换分支或操作main，goal保持active。


## 19. 10月23日追加复审：PDF图片位置解释与真实浏览器入库

对应用户最早提出的“为什么待复核、要看哪里”，按规划7.12.4落实位置解释。复用已固定的pypdfium2/PDFium对象边界、容器矩阵和页坐标转换，未新增依赖或自建版面/OCR框架。工作台展示页内图片对象编号、位置示意和原件页链接；达到遍历/层级上限或失败时明确核对整页，不将空定位当无风险。PDFium定位和扫描页渲染共用进程锁，OCR网络在锁外；没有据此宣称并发容量达标。

解析原文不被清理或改写；定位元数据进入解析/报告摘要，批准仍绑定原件/解析/报告三个摘要。质量v2规则保持，原pypdf资源含图风险与新绘制对象检测取并集，未绘制资源也不会因没有位置而获豁免。旧解析不自动重检或批准。接口仍1.3.2，动态质量报告中只增加可选元数据，OpenAPI快照一致。

### 固定原稿、失败和复验

生成4份非业务PDF，共6页，渲染后查看全部页的联系图：混合横幅/二维码式图案/无图页/inline图片；正文图片金额；整页图片附错误隐藏OCR文字层；旋转/裁切/重复嵌套Form图片。二维码式图案不是真实QR编码，不称已测二维码解码。位置根据独立编写的绘制矩阵和实际页图核对，金额/否定词由作者已知原稿验证，不由模型自行标正确。

| 验收场景 | 结果与边界 |
|---|---|
| 混合3页 | 图片对象数2/0/1；风险按页展示，原生文字5000/USD保持；无图页不凭空附加图片风险 |
| 正文图片金额 | 可见USD5000未进入文字层；仍待复核、页面显示位置，实际流程显式拒绝且0片段 |
| 错误隐藏文字层 | 原件可见5000、隐藏文字500；定位不等于OCR正确，仍待复核并拒绝，没有自动替换金额 |
| 几何与边界 | 旋转/裁切/重复嵌套Form、inline图像位置与预期一致；对象/图片/层级上限及定位异常均保留复核；未绘制资源仍保留旧含图风险 |
| 摘要与渲染 | 修改位置改变解析/报告摘要，不改原文；既有扫描页渲染保持完整PNG并保留尺寸上限 |

首次实现错误使用PdfPage上下文管理器，6项测试出现4失败/2错误，定位返回unavailable；锁定版本的PdfPage不支持该协议。改用contextlib.closing明确关闭，随后6项全部通过，无OCR/Embedding调用。首轮真实浏览器装置使用错误的入库范围显示名“项目资料”，2项后选择器超时（110.734秒），未上传/Embedding；清理独立服务/schema/临时主体后，将选择器修正为既有“项目设计”，冻结同一4份PDF到新目录复验。失败报告均保留，不覆盖或称网络问题。

### 真实依赖与浏览器结果

独立本机FastAPI服务、构建React页面、HttpOnly会话、新PG schema、临时project_design复核主体；通过页面上传混合3页PDF，quality_review/0片段、检索为空；查看两张位置示意和原件第1/3页链接，原件SHA匹配。零确认、部分确认和2/3确认均不能批准；3/3后仍需显式确认。批准202后真实Embedding得到ready/3片段，hybrid命中、3页原文逐字相同；撤回后source/quality404、查询无证据。

随后同页上传正文图片金额和错误隐藏层样本，分别显示图片风险/位置，均未勾选或批准，选择拒绝后failed/quality_rejected/0片段。38项检查全部通过，无浏览器pageerror；265.859秒包含本轮隔离服务准备、浏览器动作、真实Embedding/查询和清理，不是页面时延基准。没有LLM问答、OCR、法宝或专用rerank调用。临时服务/schema/复核主体全部清理，受控本地合成资料和日志按验收留存；未重启共享8012。

浏览器通过后复审再补“保留旧未绘制资源风险”的保守并集与回归，最终完整Python260项中245通过/15跳过（24.228秒），新增PDF测试7项全部通过。此后未重复付费浏览器流程，不能把前次归档误称逐字节相同最终后端版本。前端27项通过（102秒）、TypeScript/Vite构建通过（23.97秒，JS700.03KB，既有>500KB提示仍在），OpenAPI及独立Uvicorn/docs/鉴权烟测通过。UI实际浏览器用的是这次构建。

另对3份已有冻结真实PDF原件执行只读位置检查，共8页，逐页对象数分别37/37/37、6/0/7、9/6；这与早先提取图片资源文件数不是同一指标，不能拿它判断内容复杂度或用途。原件SHA前后未变，未读写当前业务行、调用OCR/Embedding、重解析或复用旧审批；不把位置取得等同真实完整性复核完成。

公开[机器摘要](docs/acceptance/2026-10-23-pdf-image-locations.json)记录固定检查、源码/样本/截图及原始报告摘要、失败修订和范围；原始报告、合成PDF/页图与浏览器截图留Git忽略的data/pdf-location-acceptance-20261023及-ui-v2目录。位置没有邻近文字语义、像素裁剪或可见性保证，附件覆盖、图片用途判定、Office视觉布局与独立OCR/业务金标仍待验收。仅合成无缺失资料在临时测试授权下批准，真实pending资料未放行；lfc未提交/推送/切分支或操作main，goal保持active。

## 20. 10月23日追加复审：正文、附件与链接的覆盖边界

按规划7.12.5实现只读覆盖登记，防止把附件名称或URL当作已读正文。复用pypdf公开附件列表/注释、既有Office ZIP/XML、标准库HTMLParser；不增加依赖或通用爬虫。最多100条/5000次遍历，Office关系XML解压字节总量上限2MB，超过或异常标partial。PDF任意对象的/AF关联、无注释的纯文字URL不在当前完整扫描承诺内；字面提及和链接不自动判为附件，也不证明必要附件缺失。

解析首单元保存受限清单并绑定摘要，文档公开对象、向量/词法候选、SDK来源提示、增强响应覆盖和页面传递摘要。名称/目标作文字显示，URL去凭证、查询串和片段；不执行路径、解包附件或访问链接。无清单的旧资料明确未知，不自动重解析或批准。正文独立足够仍可回答，必要附件正文未提供则应报缺口；不新增“一有附件就必须人工批准”的门槛，质量v2和权限不放宽。

| 固定场景 | 实际结果与证明范围 |
|---|---|
| 解析与契约 | PDF重名/恶意路径名附件2项仅登记，嵌入9999/8888未混进正文5000 USD；PDF/HTML/Office外链、连续正文附录、上限/异常、旧记录、SDK提示和外部来源边界通过。新增9项测试；不读嵌入字节、不发网络 |
| 真实浏览器和依赖 | 一页合成PDF经页面上传→原生解析→ready，真实Embedding/hybrid命中；公开/候选/原文接口清单摘要一致，页面展开重名登记和去敏目标，无活动外链；撤回后source/quality404、检索0。22项通过，无pageerror |
| 真实模型正文问题 | 单阶段核对返回充分、选中1条、0缺口；12.969秒，1请求/200/无重试。仅证明该固定正文场景 |
| 真实模型附件问题 | 问Annex A利率条款，返回不足、1缺口并要求附件正文，26.984秒，1请求/200/无重试。未从登记名称猜利率；不代表完整Agentic回答或业务准确率 |
| 冻结真实资料只读观察 | 3份PDF/8单元，内嵌文件均0、外链0/23/21、字面提及0/4/0；可能含导航外链，不称发现44个附件。原件SHA均未变；不读写当前业务行，不调用OCR/Embedding或批准真实pending资料 |

浏览器轮175.812秒含独立服务/PG schema准备、真实Embedding查询、浏览器动作和清理，不作时延基准。没有LLM、OCR、法宝或专用重排调用；临时服务/schema/复核主体清理完成。之后复审补Office关系字节上限及测试，最终Python269项中254通过/15跳过，17.474秒；未为此重跑付费PDF浏览器，故不宣称该轮与最终后端逐字节相同。

模型轮采用RAG专属隔离Bun1.4.3/SDK2.0.32原生Schema构建，汇丰授权qwen3.8-flash；两题仅核对阶段，不额外运行规划/草稿/答复复核。总108.687秒含准备/清理，模型实际调用分别如上；未取得费用/token完整计量，不能据此报成本。专属临时进程/目录/tunnel均清理，共享源PID与摘要保持，没有切换text默认配置或重启共享实例。

前端完整首轮30项中29通过，既有撤回测试超过原30000ms上限（175.77秒总耗时）；保留失败，不归咎网络或擅加预算。随后相关App/覆盖登记两文件串行20项通过，125.82秒，含该撤回项及3项新覆盖提示测试；其余10项首轮通过。只能说复查已通过，不能把首轮记录改写为全绿，亦未证明超时根因。类型检查、Vite构建14.51秒通过，JS701.70KB，既有>500KB提示仍在；OpenAPI快照一致，实际HTTP流程与页面已取证。

公开[机器摘要](docs/acceptance/2026-10-23-source-coverage.json)保存源码/证据摘要、检查、失败与边界；原始资料/输出、页面截图与日志留Git忽略的data/source-coverage-acceptance-20261023及source-coverage-model-20261023，公开摘要不含正文、名称、URL、资料ID或连接Secret。架构、规划、接口文档和UI说明同步更新。本层只关闭可观察范围登记；授权附件获取、跨文件版本/撤回关联、Office视觉完整性、独立业务金标、真实资料复核、主站身份/目标服务器/法宝/专用重排联合验收仍开放。lfc未提交/推送/切分支或操作main，goal保持active。

## 21. 10月23日追加复审：在途入库中断与页面显式重试

按规划7.12.6核对发现：既有启动恢复把queued/processing记为失败，retry接口也存在，但页面没有入口，恢复未追加事件。现增加“处理被服务重启中断”说明及有原件failed资料的确认重试；提示可能重新OCR/Embedding，202后沿用轮询。明确拒绝的quality_rejected、待复核、隔离、撤回和原件缺失不提供普通快捷重试，授权重检仍独立。没有自动收费重放或新增生产故障开关。

恢复事务追加interrupted事件、可用片段数归零，重复恢复不追加；保留原件/解析/质量摘要。显式retry在既有状态行锁下追加retry_requested；trusted_service仅服务调用身份，不伪称具名业务人员。服务端既有failed检查和503错误语义保持，不把查询当重试。发布仍须完成向量及词法，未ready不参与检索；本轮没有引入持久队列或宣称线程池等价Celery。

### 固定真实故障与结果

独立本机服务、唯一PG schema、合成资料与实际Embedding；先准备一份含图原生PDF待复核、一份含图原生PDF已撤回。测试装置在另一份TXT完成真实向量写入、所有向量searchable=false后，暂停于indexing阶段、词法/ready发布事务之前；再排队第二份TXT。确认只有1次文档Embedding，终止自有Windows进程，再启动新服务。不是直接改状态模拟崩溃，也不是主机断电。另以实际进程清单确认旧服务子进程已消失，避免只看到venv启动器退出便宣告故障完成；不对其他进程执行终止。

| 检查 | 实际结果与边界 |
|---|---|
| 中断恢复 | processing和queued均failed/interrupted/0片段，原件SHA/解析/来源元数据保持，分别追加1个中断事件；没有自动发Embedding |
| 隔离与对照 | 部分向量仍隐藏且查询0；待复核和已撤回行逐字段不变；不能由此推出所有审批后的OCR中断均验收 |
| 页面操作 | 显示中断与重试，点击按钮仍未重试；确认提示可能收费后才202，轮询至ready；重复重试503，未自动重投 |
| 索引与引用正文 | 旧部分向量ID被替换，向量/词法/文档片段数均1，hybrid命中原文USD5000；不将这些合成断言当业务准确率 |
| 生命周期 | 重试事件1次，另一中断排队文档未续跑；当前资料撤回后source404、查询0、retry503；待复核/已撤回对照仍未变 |

流程30项通过，浏览器14项通过（流程中的browser通过项引用该组，不把检查数量当独立质量题数）；330.265秒含两次服务准备、数据库往返、浏览器、真实Embedding/查询与清理，不是RTO或时延基准。Embedding方法调用5次：中断前文档1、显式重试文档1、三次查询各1；未取得供应商HTTP/费用/token计量，不能称5个收费请求。没有问答模型、OCR、法宝或专用重排调用；没有批准对照PDF。自有schema清理，启动器及实际服务子进程全部消失，工作台截图检查通过，共享服务不变。

### 回归和交接

新增真实PG恢复用例1项通过，84.947秒，覆盖6种状态、原件/解析快照、事件及重复恢复；无模型/Embedding。默认套件270项中254通过/16跳过（10.680秒），该opt-in用例在默认跳过组中，另行实跑，不称270项全过。前端新增确认重试/禁止入口两项，完整32项通过（109.56秒），串行文件且未改超时；TypeScript、Vite17.45秒、OpenAPI一致性和真实Uvicorn/docs流程通过，JS702.76KB既有>500KB警告保留。没有本轮失败后重放付费问答。

公开[机器摘要](docs/acceptance/2026-10-23-ingestion-interruption.json)记录代码/装置/截图/检查及清理摘要，原始材料留Git忽略的data/ingestion-interruption-acceptance-20261023；不公开schema、进程或资料ID、连接Secret和原文。架构、规划、接口、UI及部署说明同步。当前必须旧写入实例完全停止后再启动同schema单worker，不支持重叠滚动；成熟持久队列/broker、外部调用幂等、多实例恢复所有权、Linux骤停/断电、提交事务中断、审批后OCR中断与目标生产运维仍开放。lfc没有提交/推送/切分支或main操作，goal保持active。

## 22. 10月23日追加复审：专用重排协议与真实资源缺口

按规划7.12.7先读配置：rerank为disabled，URL/model/token均未配置，不能把旧适配接口当作已部署。官方资料比较Cohere v2、DashScope文本排序及Qwen/BGE自部署路径后，增加显式dashscope原生HTTP协议，不额外安装SDK或模型权重。input.query/documents与parameters.top_n/instruct、output.results分开处理，Cohere保持；不从Embedding自动借token/推URL，不自动切换地区、型号或回退LLM。现有20候选上限保持，请求采用ASCII JSON保守2MiB上限、响应1MiB；错误、缺项/重复编号、非法分数不采用排序，原文和来源保持。DashScope不发送Cohere自动截断参数，实际token数未核验，不能宣称长输入已无损通过。

### 一次真实试调与未执行项

试调前冻结6份作者编写的虚构规则/干扰材料、4道中英文金额及条件例外设计题，仅合成开发材料，尚不是绑定入库证据ID的正式评测集或独立gold。独立进程显式使用既有已授权百炼工作区配置，按官方原生路径试调qwen3.7-text-rerank；仅一次请求、两候选，无客户资料、Embedding、数据库、OCR或问答模型调用。3.063秒返回HTTP403；原适配按约定隐藏提供方正文，因此本轮没有足够证据区分模型/工作区授权、key或网关策略原因，不能说“证明模型没开通”。

未重复请求、切换模型/地区或调长预算；同一候选池的RRF/重排nDCG与Recall对照、实际hybrid→rerank→原文/撤回联合流程均**未执行**，指标留空，不填0或模拟分数。已向用户请求获授权的模型/配置位置或由部署同事申请，未要求在聊天粘贴密钥；当前尚无回复，不据此虚构服务。结束重新读取配置，provider仍disabled、地址/型号/token仍空、外发仍false；共享服务与真实资料未改。

### 失败后的运行行为与接入工具

复审发现原图重排失败后仍进入模型核对，可能再生成改写和下一轮检索；403等依赖失败无法靠改问题修复。现直接返回rerank_status=unavailable、rerank_unavailable及缺口，停止assessment/草稿/支持复核和自动补查，明确“候选重排未完成”而不是“知识库没有资料”。若已存在更优先的来源失效原因则保留。用本地HTTP403回放接实际图、分别验证增强检索/问答模式：provider请求1、模型仅规划1、无后续核对/重试、无错误正文外泄。此为机制证据，不冒称真实账号已恢复。

新增scripts/verify-reranker.py：默认只查配置不发请求，--live仅一条固定两候选合成请求，可收费；先独占创建新报告，旧文件/路径错误在请求前拒绝，不打印URL或token，不覆盖历史报告。configured_not_tested不是访问或质量证明，live通过也只证明最小合成协议/排序。capabilities.dedicated_reranking收紧为静态完整配置校验，缺DashScope token或错误地址不冒报已配置，但true仍不证明上游授权。现有HTTP1.3.2/路径/响应类型保持，新停止原因按字符串兼容。

### 验证与交接边界

| 验证 | 实际结果 |
|---|---|
| 重排契约与图 | 12项通过（0.859秒）；原文映射、DashScope/旧Cohere、异常映射、无隐式借key、大小预算、配置能力及403停止 |
| 取消清理 | 9项通过，新增DashScope静默流子场景；测试import整理后再跑9项1.606秒通过，无provider调用 |
| CLI首次 | 4项中3通过，1项的2个子场景因测试以Windows默认GBK读UTF8报告出错；无付费请求。修为显式UTF8，终端输出ASCII JSON；完整回归已覆盖修订 |
| 完整回归 | 首轮278项中262通过/16跳过（13.669秒）；增加能力校验/失败早停后，最终280项中264通过/16跳过（13.849秒） |
| 契约/HTTP | OpenAPI一致；独立Uvicorn health/docs/鉴权/来源重排契约烟测通过，无DB/模型请求 |
| UI | 本轮没有修改前端，未重跑构建/套件，不将上一轮32项标成本轮新证据 |

公开[机器摘要](docs/acceptance/2026-10-23-dashscope-reranker.json)保存源码/私有证据摘要、一次403、未执行质量实验和配置状态，原始合成题与日志留Git忽略的data/dashscope-rerank-acceptance-20261023。接口、配置模板、部署命令、评测说明、架构与规划已同步。仍需提供获授权地域/工作区URL、显式token、模型与可核验revision或私有兼容服务，再执行冻结对照及联合验收；真实独立题集与法宝/网页多源质量也未完成。不能把新适配或绿色契约测试说成真实重排可用。lfc未提交/推送/切分支或操作main，goal保持active。

## 23. 10月23日追加复审：需求交付总表与文档入口

本轮只校正文档，未改运行代码、配置或数据。README历史叙述过长且只列旧Cohere协议；接入边界图仍统一标结构化模式“待验收”，没有区分隔离实测和正式发布；架构说明仍将附件范围登记列作未实现。上述描述与第15、17、20、22节结果不一致，已据各节证据修正，未修改历史结果或扩大通过范围。

优化规划6.1新增按需求归并的交付总表，覆盖S01–S15及多源/记忆/附件：每行列已实现、已实测证据及尚未关闭的条件。README、架构、接入指南统一引用该总表；同事可据此判断应调用哪个HTTP接口、哪些服务需要申请/配置，避免把候选源码或能力声明当成正式上线。

清理核对：前期已删除重复ARCHITECTURE入口及两组PNG/SVG，见第1节。本轮未额外删除文件；ACCEPTANCE-2026-10-22、已标历史的旧规划/图源/轮次报告仍有入链引用且是设计/失败证据，保留归档，不当作当前入口。现行架构/规划内联Mermaid，不依赖旧图片。

验证：README、INTEGRATION、架构、规划、流程报告五份文档的代码围栏成对、相对文件链接与标题锚点有效；架构/规划首张Mermaid源码相同，git diff --check通过。该项是文档结构检查，未进行Mermaid视觉渲染；没有重跑Python/UI/数据库/付费模型，不把第22节结果计作本轮新增通过。

当前发布仍需独立业务答案/证据页及案件族划分、可访问的授权重排服务、真实待复核资料处置，以及汇丰常驻部署和主站真实身份/UI验收。保留已有待答复的资源/标签问题，不重复请求或反复计费碰运气；有新输入后仅复验对应行。未切分支、提交、推送、切换共享服务或操作main，goal保持active，未宣告整体完成。

## 24. 10月23日追加复审：第8/9/10套及固贷/流贷/车贷资料准备

本轮检查实际资料目录，补齐此前只有用户口述的定位证据。仅记录目录意图、文件格式/大小/SHA和完全重复关系；哈希计算读取原始字节，未提取正文或查看批注，不是内容质量/法律效力检查。

| 材料 | 文件数 / 观察 | 当前处理 |
|---|---|---|
| 第8套 | 7份PDF；目录声明更改客户与供应商名称 | 三份草稿之一，未填具体字段/值或处理结论 |
| 第9套 | 7份PDF；目录声明更改合同价格 | 未把目录意图当独立金标准 |
| 第10套 | 7份PDF；目录声明更改发票及报关单合同号 | 未上传为共享依据 |
| 固贷参考候选 | 7份：3PDF、2DOCX、2旧DOC | 待来源/版本/完整性确认，旧DOC须转换核对 |
| 流贷参考候选 | 10份：8PDF、2DOCX | 尚未Embedding或批准 |
| 车贷参考候选 | 4份：3PDF、1DOCX | 尚未Embedding或批准 |

共42份、51,886,091字节、40个不同SHA，未跳过路径。三套案例每一对都有1份完全相同文件，需连同用户关于错误变体的说明交业务方确认案件族，不能随机拆分到开发/holdout造成泄漏；重复文件本身不能证明全部案件血缘。没有在文件名中发现明确标准答案/标注文件，但没有查正文/批注或其他目录，不认定独立标签不存在。

生成本地inventory-private.json与review-worklist-private.json，保存文件关联及三份待复核任务；具体错值、正确处理、参考条文版本/页、qrels、reviewer与时间、案件族和split均未填写/批准，不伪造授权。不将故意错的客户单据当共享规范；后续RAG规范检索验收与外层AI整案审核分别取证。工作清单不能直接传入评测器获取业务分数，须先完成既有EvaluationSet独立复核契约。

准备核对五项全部通过：42份源SHA/大小再次一致、三份草稿各关联已清点7文件、无伪造批准/答案、现有load_set拒绝未复核工作清单、无跳过来源。git check-ignore确认私有清单/脚本不入库；公开摘要只保留计数与证据包摘要，不含实际路径、文件名或逐文件SHA。未修改运行代码/依赖/配置，未重跑默认回归或UI；数据库、解析/OCR、Embedding、模型、MCP均零调用，不挪用旧测试为本轮通过。

公开[机器摘要](docs/acceptance/2026-10-23-business-material-preparation.json)对应Git忽略目录data/business-evaluation-preparation-20261023；实施边界和流程图见[规划7.12.8](RAG模块优化规划.md#7128-业务错误样本与新增参考资料已定位先补可评审清单)。六份文档99个本地链接/锚点及18个Mermaid代码块的围栏检查通过、架构/规划首图相同、diff检查通过；未做视觉渲染。证据包摘要保持，公开报告不含实际路径、文件名或逐源SHA的检查通过。下一步业务方可直接按此清单复核具体错点及规范证据，而不是重新寻找资料；待答复的授权重排/标签依赖仍开放，不重复试调。未切分支、提交/推送或操作main，原件/共享服务未改，goal保持active。

## 25. 10月23日追加复审：21份参考资料的原生预检

针对第24节找到的固贷/流贷/车贷21份参考候选，使用现有原生解析和质量策略作只读预检；没有解析故意造错案例。私有装置先校验冻结SHA/大小，再逐页提取原生PDF文字，存在空文本页的整份文档暂停于ocr_required_not_run，其余PDF/DOCX走既有extract_pages→assess_pages。OCR函数与socket连接均在装置内禁止调用，未用假结果替代OCR；未连接数据库或上传服务。

| 类别 | 机械检查通过 | 质量待原文对照 | 需OCR未调用 | 旧DOC待转换 |
|---|---:|---:|---:|---:|
| 固贷7份 | 0 | 5 | 0 | 2 |
| 流贷10份 | 2 | 5 | 3 | 0 |
| 车贷4份 | 1 | 2 | 1 | 0 |
| 合计 | 3 | 12 | 4 | 2 |

14份PDF共111页，4份文件全部26页无原生文字；未视觉逐页核验，因此不能把空文本页都认作有可读文字的扫描页，也不能声称OCR已完成。15份完整原生解析得到100个单元。12份待复核的文件级原因观察为：PDF图像6、图形5、文本框5、内嵌图片2、内嵌对象2、未映射字形4，同一文件可重复归类。没有quarantined、预检异常或触发外呼保护，不代表原件没有遗漏、版式已完整识别或法规当前有效。

3份mechanically_checked仅为本地机械检查结果，不是数据库ready/已批准共享使用；尚未Embedding/建立索引。旧DOC转换命令SOFFICE未在PATH或两个常见安装目录找到，未全盘搜索、不断言无任何转换工具；未安装或启动Word、修改原件或转换扩展名。后续处理按[规划7.12.9](RAG模块优化规划.md#7129-新增参考资料原生预检按实际障碍导入)分组进行，既有上传白名单与质量策略不变。

耗时44.453秒为读取/原生提取/质量报告，不是RAG查询、完整入库或OCR时延。八项核验通过：21份唯一覆盖、源SHA/大小不变、状态计数相符、26页未伪造OCR、15份报告与摘要重算一致、解析方法原生、2份旧DOC未冒充解析、无预检失败或网络/OCR保护触发。原生提取和报告留在Git忽略目录data/reference-preflight-20261023，日志也私有；公开[机器摘要](docs/acceptance/2026-10-23-reference-native-preflight.json)仅计数与证据包摘要，不含原文/实际路径/逐文件SHA。

未改产品源码、依赖、API、UI或质量策略，因此未重跑已有默认回归或构建，不将第22节结果作本轮新增通过。无原件写入、数据库、上传、OCR、Embedding、LLM或MCP调用；没有审批真实资料或切换共享实例，未切分支、提交/推送或操作main，goal保持active。独立业务标签、可用重排资源、真实资料处置和目标部署仍开放。

## 26. 10月23日追加复审：4份26页真实OCR及限定补跑

处理第25节冻结的4份无原生文字PDF（3/9/6/8页）。首张联系表实际查看，有可见文字，但未作全页人工对照。沿用产品extract_pages、OCRClient、assess_pages与质量v2；实际本地OCR连接失败后，按既有配置调用授权视觉模型qwen3.8-flash。结果只保存在Git忽略目录，未上传到共享库、写数据库、批准或Embedding，未改模型参数/超时/共享服务。

| 阶段 | 实际结果与边界 |
|---|---|
| 首轮 | 25页尝试，24成功；3份18单元完整quality_review。末份前6页成功，第7页ConnectTimeout，第8页未尝试；389.703秒，停止并保留失败。不是输出截断，24个成功响应均finish_reason=stop |
| 连接核对 | DNS/TCP/TLS探针1.297秒通过，验证证书/TLS1.3；不发HTTP/token/模型请求，仅为补跑依据，不证明整体网络或API永久恢复 |
| 显式补跑 | 只补失败第7页与未尝试第8页，两次HTTP200/stop；末份前6页复用冻结真实OCR结果，渲染输入摘要匹配；51.375秒，完整8单元quality_review。诊断装置复用不等于产品已有断点续跑 |
| 最终解析 | 4份26单元均quality_review；前后合计27次视觉尝试，26个200、1次连接超时。26个成功响应报告38927 total tokens（30692输入/8235输出），不是费用账单，也未证明失败请求不收费 |
| 原文/质量核对 | 8项离线核验通过：首次清单及证据冻结、源SHA保持、6页真实复用、限定两页/每提供方一次、无发布副作用、解析质量摘要重算和正文对应；不等于OCR逐字正确率或法律现行性 |

本轮额外调用错误：首份3页与旧pending快照中的已OCR原件同源。独立诊断绕过文档登记，源摘要对照在请求后才完成，导致重复识别3页；已向用户说明并计入调用，不能算新增覆盖。相对该单一旧快照，新增来源3份23页完整解析；没有证明全历史去重。正式上传已有scope/原件SHA/Embedding模型去重，不能把本次装置失误归成产品没有去重；后续诊断必须先查已保存结果。未重新执行全部26页或反复换模型。

公开[首次摘要](docs/acceptance/2026-10-23-reference-vision-ocr.json)保留原失败和额外调用；[补跑摘要](docs/acceptance/2026-10-23-reference-vision-ocr-continuation.json)绑定首次核验、连接探针、续跑/装置与冻结摘要。私有原件/预览/逐页文字/路径留data/reference-ocr-20261023及data/reference-ocr-continuation-20261023，不进Git。由此21份参考候选变为3份机械检查通过、16份待原文核对、2份旧DOC待转换；新增ready仍为0，不能称整批Embedding或业务验收完成。

未改产品代码、依赖、配置、质量策略或UI，不重复第22节Python/UI测试和简单付费问答。保留逐字对照、共享授权/版本、旧DOC转换、独立业务标签和正式部署验收；lfc未提交/推送/切分支或操作main，goal保持active。完整实现和后续恢复设计边界见[规划7.12.10](RAG模块优化规划.md#71210-四份扫描参考资料真实ocr失败保存与限定补跑)。

## 27. 10月23日追加复审：没有专用重排资源时的替代路线

用户回复可能没有专用重排服务，并问是否必须开通百炼。结论：不必；现有cohere_compatible是协议形状，不要求购买Cohere，可用于待验证的私网开源模型服务。按[规划7.12.11](RAG模块优化规划.md#71211-不依赖百炼开通的重排路线)比较Qwen3-Reranker/BGE-v2-m3+vLLM、现有LLM+成熟RankLLM、已有RRF及托管API，记录官方来源、Apache-2.0声明、权重/算力/运维和协议/质量验证成本。未把较小模型、排行榜或既有覆盖核对当作已交付语义重排。

私网模型列为优先比较路线，仍需与托管API使用冻结同池/独立标签对照；不因当前缺GPU自动降质量，也不承诺现有设备可用。保持RRF基础能力时明确未关闭专用重排验收；已配置服务失败继续早停，不隐式切LLM。只添加reranker且Embedding模型/维度不变，不要求重算已有向量。部署交接与README同步，外层HTTP保持。

本节只有官方调研、代码只读核对与文档更新，未下载权重/安装框架、部署服务、改变默认disabled、重试403或再发重排模型请求。新路线尚未连通或取得质量收益，当前可用资源缺口仍开放；用户反馈已记录，不重复要求用户提供不存在的服务。未改队友模块，未切分支/提交/推送，goal未完成。

第26—27节收尾核对：7份现行文档128个本地链接/锚点、18个Mermaid代码块围栏、架构/规划首图一致、两份公开OCR摘要的隐私字段检查、首次/续跑私有证据冻结摘要及diff检查均通过；未进行Mermaid视觉渲染。私有装置/逐页结果由gitignore排除。没有为本次纯文档选型重跑Python/UI套件或付费简单问答。

## 28. 10月23日追加复审：逐页OCR问题与PDF原件入口

对应S03/S04/S06，继续检查第26节4份26页真实扫描资料。逐页查看原页及OCR文字，将问题绑定到原件、解析、页图和文本SHA；这是AI视觉诊断，没有独立逐字金标、准确率或获授权人员批准。具体资料和问题原文仅保存在忽略目录的原文复核工作单，公共报告只记类别。

| 检查或修改 | 实际结果与边界 |
|---|---|
| 文字与表格 | 1页确定错字/缺词，2页横向空白表单丢失行列结构；表格没有填入业务数值，不能称已证明真实金额错列。其余页没有新增确定缺陷记录，不代表全部正确 |
| 使用范围 | 另1页带资料使用范围提示，OCR与该标记一致；属于来源授权待确认，不是OCR错误。确认前不再将该份资料用于模型请求或共享发布 |
| 页面修复 | PDF逐页原件链接移出可选图片位置组件；没有位置元数据的旧OCR也能逐页打开。只改RAG复核组件与原有工作流测试，未改质量v2、审批权限、API或队友模块 |
| 实际浏览器 | 冻结真实PDF/3页OCR文字，临时合成身份与内存引擎，内存中省略可选位置字段复现旧版；真实构建、FastAPI、Cookie、鉴权原件路由。22项通过：三页链接、原件SHA/安全响应头、第2页新窗口地址、未勾选不能批准、无写请求/外网/模型调用等。没有证明阅读器显示指定页的像素，未连接真实数据库或Embedding |
| 失败与复测 | 初次装置假设冻结OCR没有位置元数据而启动失败；实际保存结果已有该可选字段。修正为显式兼容性投影，保持原始数据不变后通过，首轮失败与日志保留。关闭PDF窗口后临时服务记录Windows连接重置回调，未发现浏览器页面错误；不宣称服务日志零异常 |
| UI回归与构建 | 同次页面补丁此前完整UI 32项、TypeScript检查和Vite构建通过；本次定向重跑批准工作流1项通过/18项跳过，4.97秒，不重复计全套。构建JS约702.82KB，既有体积警告保留，未做性能通过声明 |
| 当前本机入口 | 两次只读GET确认8012的index/JS与本地新构建一致；刷新页面可加载。没有重启共享后端、复验其全部运行配置或发布到汇丰服务器 |

新增[机器摘要](docs/acceptance/2026-10-23-reference-ocr-visual-review.json)。私有工作单、26页图文/14张联系表、观察记录与核验在data/reference-ocr-visual-review-20261023；浏览器两次记录在data/reference-ocr-page-links-20261023及-v2。7项离线一致性核对通过（不是7个业务场景）：原件/解析不变、图文/联系表SHA、26页观察登记、四处问题版本绑定、浏览器及清理、失败保留、定向工作流。所有观察不自动转换为批准；仍无新增ready资料、新OCR/模型/Embedding/数据库调用。临时浏览器与服务已结束，既有8012进程未重启。

已同步架构入库节点、规划3.2/6.1及[7.12.12](RAG模块优化规划.md#71212-逐页ocr问题与pdf复核入口)，比较成熟方向/表格解析路线并保留许可证、资源和实际质量缺口；仅调研，未安装模型或改写OCR。后续解决有证据的文字/表格问题与授权，不靠关掉复核制造入库成功。未切分支、提交、推送或操作main，整体goal保持active。

收尾检查：8份现行文档137个本地链接/锚点、18个Mermaid围栏、架构/规划首图一致；新旧冻结证据、UI源码/构建摘要、公开摘要隐私字段与diff检查通过。未做Mermaid视觉渲染。真实资料、页图、OCR文字和浏览器截图继续由gitignore排除。

## 29. 10月23日追加复审：两份旧DOC的独立转换与原生解析

处理第25节冻结清单中两份legacy_conversion_required参考资料，没有重新扫描案件目录。按[规划7.12.13](RAG模块优化规划.md#71213-旧doc参考资料的独立转换与核对)使用本机已装Word 16.0.19127.20860，只读打开独立副本、禁用宏与外链/字段自动更新、导出全篇PDF，保留原DOC/PDF摘要和关联。沿用既有解析器/质量v2，没有增加模块内DOC支持、模型依赖或服务器Office自动化。

| 环节 | 实际结果与边界 |
|---|---|
| 转换 | 2份PDF分别2/4页，与Word分页一致；成功执行36.5秒。源文件及副本SHA不变，未改原DOC扩展名或覆盖原件 |
| 原生解析 | 6页共3901字符，均native_pdf；两份mechanically_checked，无OCR请求。该状态只代表当前机械规则，无授权、效力、完整性或业务批准含义 |
| 正文核对 | 每页Word主文档正文与PDF提取文字去空白后完整相同；原始文本和额外分类文字均保存。初始整段跨页比较的1+3段未连续匹配由页间分类标记造成，逐页比对没有缺段；保留原诊断，不虚报修复了4段漏文 |
| 视觉核对 | 6页PNG/3张联系表均实际查看，未观察到乱码、重叠、裁切；签发落款跨页保留Word分页。没有独立第二渲染引擎的源DOC对照、全面Word故事区域盘点或获授权人员审批 |
| 使用范围与版本 | 一份PDF带受限分类及取消注记，需确认资料共享/处理授权和法规版本；另一份的公开标记也不自动授予本项目入库权。尚未上传、批准、Embedding或增加ready资料 |
| 失败与清理 | 前4次未打开本批资料/生成PDF：两次句柄定位假设错误、一次COM显式Missing参数绑定失败、一次Windows PowerShell执行策略拒绝。均保留记录；未更改/绕过执行策略，最终现有PowerShell四参数只读打开成功。首次自建空Word实例按PID/创建时间/无可见窗口清理，其余自有实例正常退出，Word设置恢复，不关闭他人会话 |

5次驱动执行合计94.905秒，仅是各次执行时间之和，不含研究、调试和渲染，也不作为用户入库或服务器性能指标。9项离线一致性核对通过：冻结来源ID、原件/副本、装置版本、PDF页数/原生解析、逐页正文与分类文字、渲染摘要、视觉观察登记、失败保留及Word清理。它们不是9个业务题通过。无模型、OCR、Embedding、数据库或MCP调用；没有改产品逻辑、依赖、共享配置、前端构建或重启共享服务，因此不重复执行上一轮Python/UI/浏览器或付费问答。

[机器摘要](docs/acceptance/2026-10-23-legacy-doc-conversion.json)只包含必要计数；原DOC副本、PDF、正文、页面、来源路径、失败及复核工作单均在忽略目录data/legacy-doc-conversion-20261023及-v2/-v3/-v4/-v5。当前21份参考资料为3份原生预检机械通过、16份待对照、2份转换候选待授权/原文复核，新增发布仍0；此前扫描件错字/表格问题未因此解决。

正式云端转换服务、原件/转换版本治理接线、资料授权/现行性和业务验收仍开放，不把一次性本机Word操作列为汇丰已部署能力。架构入库说明、README与规划6.1同步；保持lfc，未提交/推送/切分支或操作main，goal继续active。

收尾核对通过：8份现行文档142个本地链接/锚点、18个Mermaid围栏及首图一致；转换原件/冻结证据、质量报告重算、前轮OCR/UI证据、公开摘要隐私字段和diff检查保持。未做Mermaid视觉渲染。本机Word进程数已核对为0，两份候选PDF及工作单均由gitignore排除。

## 30. 10月23日追加复审：受控文字修订与真实向量发布

修复用户处理已确认错字时只能拒绝/重新OCR的流程缺口。候选升级0.5.6 / HTTP1.4.0，质量策略仍v2；新增quality-correction接口、当前会话能力声明、React单元编辑/取消/确认/历史，以及同schema的document_text_corrections审计表。只改RAG模块，未改模型或放宽OCR放行标准，没有把真实参考文件批准发布。

```mermaid
flowchart LR
  A[合成PDF原图5000<br/>隐藏文字层500] --> B[上传后待复核<br/>未Embedding]
  B --> C[对照原图修订为5000<br/>保留原文字与新版本审计]
  C --> D[保存后旧勾选清空<br/>仍不可检索]
  D --> E[重新核对并明确批准]
  E --> F[真实Embedding / hybrid<br/>检出修订文字]
  F --> G[撤回后0召回<br/>原件与quality为404]
```

| 验收层 | 本次实际结果与边界 |
|---|---|
| 参数与后端回归 | 默认套件287项：265通过、22个独立环境用例跳过，12.286秒。之后仅新增事务故障用例并定向运行，没有为改测试再次跑全套；默认结果不冒充当前全部288项已全量实跑 |
| 独立PG专项 | 第一组7项全部通过、467.444秒（6个实际PG用例+1个参数用例）；另1项事务回滚/次数上限定向通过、69.462秒。覆盖旧摘要、错scope/过期身份、原件篡改/缺失、乱码、只允许待复核/已拒绝、并发只一个成功、隐藏旧片段、新批准复用文字不再OCR、重检保留历史。向量写入为测试桩，此层不冒充真实Embedding |
| UI机制 | 4文件36项通过，130.33秒；修订取消不请求、保存需确认、清旧勾选、新摘要与历史、错误不重发、旧后端无能力则隐藏入口；类型检查通过，Vite构建17.18秒。JS706.25KB有既有500KB体积提示，未以关闭提示掩盖 |
| 隔离HTTP | uvicorn启动、health/docs/OpenAPI、鉴权通过；快照已显式更新并check匹配。旧查询/证据形状回归保持，现有1.3.x调用不需改请求 |
| 真实浏览器与依赖 | 复用已有合成hidden-layer PDF并实际查看原图，原图“VISIBLE USD 5000 NOT 500”、原生文字层含500。实际页面编辑/取消/确认保存、原件SHA保持、新摘要与旧摘要409、历史可见、保存后未批准、重新勾选批准202、实际Embedding ready、hybrid精确返回修订全文、撤回空召回/原件与quality404，共30项浏览器检查通过 |
| 发布与审计核对 | 另7项后台/存储核对通过：原件副本SHA不变、原文字层与新文字审计保留、批准主体与修订主体为同一合成身份、最终withdrawn，实际1次文档Embedding方法调用。成功轮另2次查询Embedding，零OCR/问答模型/MCP/rerank调用；方法次数不是供应商计费记录 |
| 清理与时延 | 成功轮203.235秒包含建表/服务启动/浏览器/数据库核对与清理，不是用户问答或生产性能基准。自有服务停止、随机schema删除、临时principal删除均验证；没有切换或重启共享后端，没有提交/推送/切分支或操作main |

失败没有覆盖：首轮脚本Embedding导入路径错误，8.141秒，服务初始化前退出，零模型调用；第二轮子进程新建SSH失败，23.859秒，父进程可连，根因未确定。修订测试为复用父进程已建立的临时私网隧道，只影响测试进程环境，不改服务配置。第三轮在确认保存后30秒观察超时，163.750秒退出，保存结果当时未取证，不能写成确定未保存；仅有1次查询Embedding、无文档Embedding。保留旧脚本/日志，未重发原文档修订。

第四轮在新隔离资料上增加安全请求计时、将观察窗口改为90秒，并省去已经证明的待复核付费重复查询。实际保存200耗时7.547秒，旧摘要409耗时3秒，新批准202耗时5.765秒；不能据此确定上一轮超时根因已修复，后续仍需目标环境延迟/失败取证。成功后不再重复收费此场景。前四轮合计实际文档Embedding方法1次、查询Embedding方法3次；没有重新OCR或问答调用。

真实参考文件的1页错字、2页表格结构缺失仍待授权修订或更好的版面/OCR服务；本轮合成文字层修订不能证明它们已修好，更不证明法规效力或贷款审核准确率。新审计表的备份恢复尚未演练，已写入部署/恢复待办。原图、页面截图、修改记录与失败在忽略目录data/text-correction-20261023及-v2/-v3/-v4，公开[机器摘要](docs/acceptance/2026-10-23-text-correction.json)仅保留计数和边界。架构、规划、HTTP/OpenAPI、README、UI及部署文档同步；完整目标继续active。


## 31. 10月23日追加复审：修订审计表协调恢复

第30节引入document_text_corrections，但第18节恢复演练早于该表。本轮按[规划7.12.15](RAG模块优化规划.md#71215-修订审计表的协调恢复)补实际恢复证据，没有修改产品逻辑、HTTP/UI或模型配置，不重复收费样本。服务源码仍0.5.6 / HTTP1.4.0，尚未发布。

```mermaid
flowchart LR
  A[3份合成原件<br/>4条实际修订审计<br/>待复核 / 拒绝 / 撤回] --> B[停自有执行器与连接池<br/>全schema与原件归档]
  B --> C[仅自有schema模拟丢失<br/>同库同名空目标恢复]
  C --> D[启动组件前只读核对<br/>表内容与定义 / 原件逐字节一致]
  D --> E[篡改审计actor可检出<br/>恢复原值后精确一致]
  E --> F[显式新修订可继续<br/>旧摘要 / 已撤回仍拒绝]
```

| 环节 | 结果与边界 |
|---|---|
| 真实存储 | 实际模块初始化创建4张表、向量/HNSW/词法索引；3份合成文本原件与4条实际修订事务。转录和风险状态由测试播种，无真实OCR；向量/词法均0行，不冒充本轮真实Embedding或检索验收 |
| 官方归档恢复 | PG服务器16.15，Linux原生PG16客户端，APT候选包逐一SHA验证，仅解压到自有临时目录；custom归档含审计数据，下载副本SHA一致。同库同名schema在确认空目标后单事务恢复，未使用clean/改名/覆盖共享数据 |
| 完整性 | 先只读核对，后实例化存储组件；全部4表的行数、内容、列/约束/索引定义及3份原件精确一致。修订前后单元、源/前后解析与报告摘要、主体、理由、时间逐字段保持 |
| 反例 | 仅修改1条审计的同长度操作人、保持4行，清单明确failed；还原后完整清单重新passed。此处失败为预期拒绝，无需重跑模型或重新入库掩盖缺失 |
| 恢复后状态 | 待复核、failed/quality_rejected、withdrawn保持，0片段且无批准；显式修订追加第5条并仍待复核，旧版本摘要和撤回资料修改均冲突。为实际存储契约，不是新一轮HTTP/UI或企业身份验收 |
| 验证与清理 | 25项固定检查全部通过，耗时494.172秒含数据库往返、工具准备、归档和清理，不称RTO/业务时延。随机自有schema、远端工具/归档临时目录均删除并核对；本地合成证据留在忽略目录 |

全程0次OCR、Embedding、问答、MCP和重排调用；未改真实资料、共享服务或配置，未切分支/提交/推送/操作main。上一轮34份私有证据与17份产品/构建摘要仍匹配，因此不重复未受影响的Python/UI/浏览器套件。本轮执行装置、PG归档、原件、全表清单与篡改负例保存在data/correction-restore-20261023；公开[机器摘要](docs/acceptance/2026-10-23-correction-audit-recovery.json)不含主体、原文、实例/资料路径或凭证。

本结果补齐第30节“新审计表备份恢复”的隔离冷恢复缺口；历史报告与冻结证据不改写。跨机/跨库/PITR、备份后的最新撤回与外部授权协调、正式保留/加密/权限及部署负责人签认继续开放，不能据此开放旧快照。业务金标、真实OCR/表格质量、可用重排服务及同池评测、AI/MCP与汇丰常驻部署仍待对应验收，整体goal保持active。


## 32. 10月23日追加复审：Markdown架构图实际渲染

补用户要求的“能看懂且实际验证”的文档证据，沿用AI模块的Mermaid格式。按[规划7.12.16](RAG模块优化规划.md#71216-markdown架构图的实际渲染与阅读核对)使用官方Mermaid12.2.0（MIT）及既有Edge，在本机loopback实际渲染10份文档22图；未加入产品依赖或执行npm脚本。包字节通过registry integrity比对，不等于独立来源签名验证。

| 核对项 | 实际结果 |
|---|---|
| 首次渲染 | 22图全部成功，说明原文无本版本解析错误；实际查看总图、入库图与查询图，发现总图过长/左侧边缘标签裁切、入库横图缩小后难读 |
| 修改 | 架构和规划的相同总图精简为模块边界，约1168×2009降至736×1059；细节仍在正文/部署子图。入库图从横向3008×399改为纵向799×2184，保留质量拦截、修订、重新确认、发布与撤回路径。仅3个图块内容变化，涉及2份源文档 |
| 复验 | 22图全部成功；无浏览器错误或外部请求，DOM未发现标签越出SVG和HTML标签溢出。实际查看10张核心图，另12张仅自动渲染与边界检查；不能以DOM检查宣称所有线条/文字都无重叠 |
| 格式与边界 | 仓库文档仍为Markdown Mermaid，SVG/PNG只存忽略目录data/mermaid-acceptance-20261023作QA。该特定版本浏览器结果不代替GitHub/Codex各宿主渲染器验收，也不证明业务语义和实际功能全部正确 |

公开[机器摘要](docs/acceptance/2026-10-23-mermaid-architecture.json)列范围、尺寸和观察边界，初轮/复验源码、渲染、DOM结果与观察均保留。上一轮真实发布/恢复私有证据和17份产品/构建摘要保持；本轮0次模型/Embedding/OCR/数据库/MCP请求，产品逻辑/接口/共享配置不变，未提交/推送/切分支或操作main。

架构图展示的可选重排与结构化候选仍受原验收门槛约束，不能把图示简化理解为已经部署。真实资料OCR/表格质量、独立业务答案/证据页与holdout、实际重排质量、外层AI/MCP身份和汇丰常驻部署仍开放，整体goal保持active。


## 33. 10月23日追加复审：自部署重排完整输入契约

回应“是否必须开通百炼”：无需绑定厂商，开源模型服务或现有LLM排序均可比较；LLM排序尚未实现，RRF已有但不等于语义重排。按[规划7.12.17](RAG模块优化规划.md#71217-自部署重排的完整输入契约与资源交接)补显式vLLM配置，无真实模型部署或收费调用。候选源码仍未发布，HTTP1.4.0/OpenAPI不变。

| 核对项 | 结果及边界 |
|---|---|
| 资源 | 本机和当前测试云机只读核对，未安装依赖/下载模型/改变服务。时点内存和既有GPU信息不足以承诺目标质量/时延；缺独立资源与实际模型测试，不等于开源路线不可行 |
| 输入与分数 | vLLM独立适配按固定官方0.32.0协议显式请求不截断/激活分数；中英长文尾部例外与USD5000/500完整发出，排序映射保留原文/来源，提供方返回正文不替换原件；原Cohere/DashScope协议保持 |
| 失败 | 合成HTTP400上下文错误使问答与证据路径各仅1次重排、停止后续模型且不泄露原错误；raw logit/缺失/重复映射拒绝。字节超限在网络前失败，取消关闭流；服务器是否真正遵守策略仍未验 |
| 回归 | 目标28项通过；默认全套291项：268通过/23跳过，测试体13.512秒（含进程启动24.406秒）。OpenAPI一致性通过9.265秒；独立HTTP健康/docs/鉴权7.657秒通过并清理进程。新增3项加预算/取消子场景，均为合成契约测试 |
| 实际模型验收 | 本轮0次真实rerank/问答/Embedding/OCR/MCP请求；没有nDCG收益、业务准确率或生产时延结论。单次百炼403仍未归因；真实私网/托管服务及独立同池评测待资源落实 |

测试日志与代码摘要保存data/vllm-adapter-20261023，公开[机器摘要](docs/acceptance/2026-10-23-vllm-reranker-contract.json)仅含范围/计数/边界。规划、架构当前状态、API说明和部署交接同步；图源码未改变，沿用第32节的同版本渲染证据，不称本轮重新渲染。UI、共享配置/服务、真实语料与main均未操作，未切分支/提交/推送。整体goal仍active，真实重排效果和汇丰常驻部署不因接口测试通过而关闭。

## 34. 10月23日追加复审：HTML表格金额边界

检查已定位的表格完整性问题时，实际解析合成HTML复现相邻th/td文字直接拼接：Currency/Amount变CurrencyAmount，USD/5000变USD5000。补[规划7.12.18](RAG模块优化规划.md#71218-html原生表格的单元格边界)，使用既有标准库HTMLParser回调保留单元格分隔，不新增OCR/版面引擎依赖。

| 验收项 | 实际结果及边界 |
|---|---|
| 原生简单表格 | 中英表头、USD/EUR及5000/500、相邻数字50/00、空单元格、内联文字/实体、否定和表后例外保留；常见省略单元格关闭标签仍有边界。不生成缺失金额，不将无填值当0 |
| 复杂表格 | colspan/rowspan和嵌套表标html_complex_table_structure，工作台中文提示原表行列/金额对应关系；只保留线性文字，不宣称合并网格或浏览器版式完整。简单原生表格不新增复核门槛 |
| 文件实测 | 3份合成HTML由实际解析器离线读取，原件SHA、文字、质量报告保存；简单与省略关闭标签2份机械检查通过，合并表1份待复核。未创建知识库文档、批准、Embedding、检索或执行HTML脚本 |
| 回归 | 新增解析4项，默认295项：272通过/23跳过，测试体8.792秒（含进程启动14.953秒）。中文风险提示测试1项通过3.766秒；类型6.469秒、构建21.531秒（Vite内部20.12秒）、OpenAPI10.047秒、隔离HTTP8.703秒均通过。前端只重测受影响提示，未声称全套UI/真实浏览器重验 |
| 保留缺口 | 扫描页旋转/复杂OCR表格、CSS隐藏/布局、独立准确率与金额语义、实际模型重排、主站/汇丰部署继续开放。旧HTML不会自动重建索引，沿授权重检后方应用新解析 |

原件/解析/日志保存在data/html-tables-20261023，公开[机器摘要](docs/acceptance/2026-10-23-html-table-boundaries.json)不含真实资料。没有付费OCR、Embedding、问答、MCP、重排或数据库请求；隔离HTTP自有进程已结束。Vite包约706.40kB，保留既有500kB提示而不调阈值；本地UI产物更新，未重启/切换共享后端。图源码/HTTP契约/部署依赖不变，不称本轮重新渲染或服务器上线；未切分支、提交、推送或操作main。目标保持active。

## 35. 10月23日追加复审：扫描表格指令与识别版本

按[规划7.12.19](RAG模块优化规划.md#71219-已漏结构扫描表的定点方向与输出诊断)，仅复验第28节已漏结构的一页空白表，原PDF/冻结页图/旧OCR摘要验证一致。Pillow正交转正90度，逆旋转像素一致；方向由AI视觉选定，未交付自动方向分类。未处理另一份带不予公开标记的资料。

| 项目 | 实际证据及边界 |
|---|---|
| 两次真实OCR | 原获授权qwen3.8-flash/同端点，最多2次且无自动重试；均HTTP200/stop、max_tokens=2000。转正图配旧指令8.360秒仍是平铺表头；同图新指令6.734秒输出8列、2空白行，合计2694 tokens（输入2418/输出276）；实际账单金额未核实 |
| 观察范围 | AI对照原页标题、8表头、两行空白与页码；机械核对8列/2行/空格，没有编造填值。原表本来没有业务金额，因此不证明金额转录准确性。单页各一次，历史未转正结果不构成随机对照，不宣称一般速度或准确率提升 |
| 候选实现 | 产品采用与实际请求完全相同的table-preserving-v1指令，逐页保存模型和指令版本、参与解析摘要；扫描PDF与图片支持，旧OCR服务不要求伪造版本。原模型/输出预算/失败校验保持；无自动转正，不追溯重算或批准旧文档 |
| 测试与失败 | 首次新增测试有无用fixture导入，收集失败；已删除并补PDF分支测试。最终新增4项通过（测试体0.327秒）；默认299项中276通过/23跳过，测试体10.810秒、含启动17.172秒。OpenAPI6.766秒、隔离HTTP6.390秒通过并清理自有服务 |
| 回放与治理 | 冻结真实完成文本经解析器离线回放，保留文字/识别元数据并仍quality_review；这是Mock客户端读取缓存，不是新OCR、批准、Embedding或问答测试。旧证据全部摘要保持；没有真实库读写、批准或共享配置/服务切换 |

公开[机器摘要](docs/acceptance/2026-10-23-ocr-table-prompt.json)不含正文、资料路径、地址或凭证；诊断原始结果与回归日志在忽略目录data/table-orientation-20261023。产品0.5.6/HTTP1.4.0仍为未发布候选。UI/图源码未变，未重复构建或图渲染；未切分支、提交、推送或操作main。

本轮有单页结构改善和代码验收进展，整体goal保持active：新指令对未转正图、另一个已漏结构页、带金额/合并/密集表格、独立质量标签和业务准确率未验；真实重排服务与同池对照、外层AI/MCP联合身份/权限、汇丰常驻部署仍需各自证据，不能被299项回归代替。

## 36. 10月23日追加复审：Linux入库进程强制中断恢复

按[规划7.12.20](RAG模块优化规划.md#71220-linux入库进程sigkill后的恢复)补当前交付总表中的Linux应用骤停场景。复用第21节中断装置与第17节临时非rootsystemd隔离，合成TXT/XLSX、独立首次不存在的schema/原件目录；未重启或替换共享服务。新增装置生成首轮因旧脚本分隔符不匹配而失败，修正时尚无远端执行或模型调用；之后真实远端执行仅1轮，无自动重试。

| 验收范围 | 实际结果与限制 |
|---|---|
| 实际故障 | Linux DynamicUser单元内非root驱动，真实Embedding写入隐藏向量，暂停在发布事务前；第二份TXT排队。Popen.kill结束自有HTTP进程，实际returncode=-9；不是SIGTERM优雅停机或模拟状态赋值 |
| 重启 | 同一独立存储重启；processing/queued均failed/interrupted、片段计数0，原件SHA/解析/来源快照和旧事件保持，仅追加中断事件。待复核/已撤回两份XLSX对照行保持，隐藏向量仍不可检索，不自动Embedding |
| 显式恢复 | 中断查询0；POST retry返回202，重复请求503；重新Embedding后ready1片段，旧chunk编号替换，向量/词法各1，hybrid唯一命中且USD5000原文保持。原件SHA一致；撤回后原件404/查询0/重试拒绝，另一排队文件不自动重放 |
| 计数和时间 | 驱动41项全部通过，隔离/结果控制4项通过；5次Embedding方法调用，每次1条，达到执行前约束上限。未单独采集提供方HTTP/费用账单，不把方法计数当计费证明。驱动5.787秒，远端整体41.376秒含安装/准备/清理；不含本机证据下载，不称RTO或生产时延 |
| 清理与边界 | 自有服务、schema、state与候选代码目录清理已核对，共享预览runtime PID/代码摘要保持。0次OCR/问答/法宝/重排，真实资料未读取/批准；不重跑浏览器。单worker/应用进程骤停不覆盖整机断电、事务中故障、审批后快照边界或多实例/持久队列 |

原始装置、捆绑产品清单/摘要、systemd日志、Embedding方法计数、合成原件和报告保存在忽略目录data/linux-kill-acceptance-20261023；公开[机器摘要](docs/acceptance/2026-10-23-linux-ingestion-sigkill.json)无地址/凭证/业务正文。产品/UI/图源码未改，上一轮5份产品/测试摘要保持，不重复299项默认回归、UI构建或图渲染；本轮真实Linux依赖安装及pip check通过，无新增依赖。未切分支、提交、推送或操作main。

这补齐Linux单进程中断技术场景，整体goal保持active；独立业务/OCR标签、真实专用重排及同池质量、主站真实身份/权限、跨模块MCP与汇丰常驻部署和运维签认仍未完成。

## 37. 10月23日追加复审：AI消费端引用定位与权限边界

按[规划7.12.21](RAG模块优化规划.md#71221-ai消费端原文定位与权限的交接核对)，读取当前主站实现并冻结源码摘要，不修改AI/前端同事文件。由当前RAG Pydantic响应schema生成带document/chunk/reader/source/metadata的合成来源，用主站原函数及MockTransport逐级回放。回放只验证字段和编号传递，没有启动跨服务RAG/SDK或真实浏览器，不能据此宣称主站联合联调通过。

| 检查 | 实际结果与边界 |
|---|---|
| 已接线部分 | 主站调用/retrievals，business_rules/reference、服务端Bearer，不转发任务号或用户JWT；原文/页码保留，外层E1能解析到当前候选chunk。15项既有assistant_knowledge测试通过，测试体0.037秒、含进程1.578秒 |
| 定位丢失 | assistant_knowledge输出省略reader_url/source_url；_rag_search/prepare_evidence进入runtime前丢document_id/metadata，最终citation仅保留chunk作为source_id、标题、页码和短摘要。主站AssistantView源码只有展示，没有RAG原文入口；这是静态UI核对，不是浏览器操作结果 |
| 真实局部鉴权 | 复用主站现有内存SQLite/JWT fixture，调用实际ASGI v1会话路由：owner200，匿名/非法JWT401，其他未邀请reviewer404，operator403；有效签名但role声明与DB冲突的operator仍403。6项全部通过；没有真实人员/案件，不代表知识库原文代理或生产SSO权限通过 |
| 装置纠正 | 首轮额外给已带前缀router挂前缀，添加了多余的测试路由；目标v1请求仍走原路由，初轮通过不据此发布错误路径。保留初轮证据/装置源码，去掉重复挂载后回放与6项鉴权再验通过，3.656秒；未重跑未变的15项适配测试。主站/前端源摘要前后保持 |
| 生命周期缺口 | RAG内部current_evidence检查ready/质量/模型/searchable；普通content/source接口还供待复核读取，200不能作为当前可召回证明。外层答复生成/历史引用仍需保留描述符、有效性检查及主站授权原文代理；不能把本轮会话ACL检查等同于该链路 |

原始回放、每级输出、路由清单、两轮装置与日志在忽略目录data/ai-rag-boundary-20261023及-v2；公开[机器摘要](docs/acceptance/2026-10-23-ai-consumer-boundary.json)仅列范围/结果/缺口。0次模型/Embedding/OCR/法宝/重排/外部HTTP，0次共享库访问。RAG与主站产品代码、UI/图源码均未改，不重跑299项RAG默认套件、构建或图渲染；当前仍0.5.6/HTTP1.4.0未发布候选，lfc未提交/推送/切分支/main操作。

已同步接入指南、HTTP语义与架构边界；[规划7.12.22](RAG模块优化规划.md#71222-外层ai可调用的证据有效性检查)明确下一步在RAG内提供无模型调用的批量有效性检查，本节检查时尚未实现。AI侧描述符/窗口映射、原文代理与真实JWT/浏览器/撤回联合验收仍开放，整体goal保持active。


## 38. 10月23日追加复审：外层AI证据有效性接口

针对37节确认的外层生命周期缺口，按规划7.12.22实现独立RAG只读接口；不改主站适配或用户授权。候选0.5.7 / HTTP1.5.0，尚未发布或切换共享服务。

| 项目 | 实际结果与边界 |
|---|---|
| 接口 | POST /api/v1/evidence/validate、默认false的capabilities.evidence_validation；PostgreSQL报告支持。1—20个本地共享描述符、实际流式32768字节、严格UUID/hash/窗口/范围；返回按位置current或unavailable_or_changed、整体all_current、UTC检查完成时间，不回原文/ID/失效原因 |
| 存储检查 | 一次有界数据SELECT联合文档/片段的scope、ready、当前质量策略/审批、searchable与两侧Embedding模型；精确比较完整片段，或窗口文字及父摘要/Unicode码点长度。重复/同父不同窗口保留位置；READ COMMITTED只证明该次读取，10秒SQL超时，不形成持续有效租约 |
| 真实PG专题 | 7项全部通过，其中3项使用真实隔离PostgreSQL随机schema与合成SQL片段：质量/审批/旧模型/范围/隐藏向量、精确窗口/错配ID/同ID文字变化、真实HTTP撤回与服务重检后旧描述符失效。单数据SELECT观测通过；不调用向量客户端。测试体332.816秒，进程338.734秒，非接口时延或质量基准 |
| 鉴权与失败 | 无/错服务凭证401；不合法输入422、实际分块字节超限413；非PG和SQL故障503，内部错误不外泄，失败不返回假核验结果；成功和错误no-store。沿用既有服务Bearer/受控本机会话，无新增用户权限 |
| 回归与运行 | 默认306项中280通过/26显式依赖跳过，测试体10.759秒；OpenAPI导出与一致性检查通过，隔离uvicorn健康/docs/鉴权通过8.547秒后清理。不改UI，未重复前端构建 |
| 兼容性 | 从已冻结0.5.6包校验提取50个产品源/契约文件，独立导入生成基线OpenAPI；25条既有路径及28个既有schema保持（Capabilities只增默认false字段）。新增端点与类型，不新增表、索引、依赖或模型配置，不改旧content/source用途 |
| 文档与图 | 更新架构、规划、接口、接入、部署与版本说明；两份新增生命周期子图一致，官方已有Mermaid12.2.0/Edge本地渲染6节点、无错误/外发/标签越界，PNG已实际查看。PNG/SVG仅QA证据，交付文档仍Mermaid；总图源码保持相同 |
| 失败记录 | 图装置首次未统一Windows CRLF，未找到图；基线兼容性装置首次只提取Python漏掉pkulaw JSON契约，导入失败。修正各装置后通过，不是产品问题，未重跑已通过PG/回归或付费请求 |

公开[机器摘要](docs/acceptance/2026-10-23-evidence-validation.json)，忽略目录data/evidence-validation-20261023保存专题/回归/HTTP/OpenAPI日志、冻结基线比较和图QA。0次Embedding/OCR/LLM/MCP/重排调用，不读取或批准真实业务资料，不重启共享服务。未切分支、提交、推送或操作main。

主站需保存可信完整来源描述符和外层E编号映射，在答复发布前/历史引用读取时调用并处理失效，再按真实用户/任务/知识范围授权代理原文。当前没有该联合接线/浏览器撤回验收；网页/法宝生命周期不由此认证。真实专用重排、独立业务gold、汇丰常驻部署/身份及正式运维验收仍开放，不能用本接口的通过关闭整体goal。

同轮内部缓存复审：发现原current_evidence仅验证ID/状态，正文同ID更新可能沿用旧文字，已补完整文字摘要或父片段/精确窗口/Unicode偏移/父ID比对。真实随机schema PG定点1项通过（70.635秒测试体、76.062秒含启动），证实旧完整片段及未改开头窗口在父正文变化后均失效，错配父ID也被拒绝。默认306项中280通过/26跳过（8.814秒），0次模型调用。首次定点装置因tests导入路径收集失败，未进入PG；改用discover后通过。原final-verification.json保留为补验前历史，当前源码与补验日志由content-final-verification.json记录；未改HTTP契约/图/UI或同事源码，不重复相关验收。

## 39. 10月23日追加复审：阶段内来源变化的停止原因

按规划7.12.22追踪内部失效检查：原实现能在模型调用前拒绝旧依据，但覆盖核对捕获通用异常后错误标为模型未完成。修正受限错误code传递和最终结果归因，初筛/后续批次/联合核对清除失效支持及旧缺口，草稿/答复复核保留source_withdrawn，停止自动改写和后续模型调用。候选0.5.7/HTTP1.5.0，未发布，不新增依赖或改动同事模块。

| 范围 | 结果及限制 |
|---|---|
| 失败复现与控制测试 | 首轮4项测试有8个子场景失败，实际stop_reason为assessment_unavailable或verification_unavailable，确认原因被吞并。最终4项通过，测试体0.235秒；覆盖回答/仅证据、后续批次/联合核对、答复复核及实际ASGI JSON/SSE。数据库与模型在这些控制测试中均为替身，不称真实业务或浏览器验收 |
| 真实PG定点 | 独立随机schema/合成文字，保留实际检索、分窗、图与SQL当前性检查；在初筛前真实SQL更新同ID正文，返回source_withdrawn、无旧来源、覆盖失效与重新检索提示。只有一次合成规划替身调用，未调用核对/草稿/复核或重复检索；向量提供方仍为fixture，不称真实Embedding。1项通过，测试体63.059秒、含进程73.781秒 |
| 最终回归与运行 | 默认311项中284通过/27显式跳过，测试体8.822秒；OpenAPI一致性10.750秒、隔离uvicorn/docs/鉴权11.094秒通过并清理。PG之后补清除旧批次缺口，由最终分批/联合控制测试与默认回归验证，未重复PG。UI/图源码未变，不重复构建/渲染 |
| 初轮装置偏差 | 初轮HTTP测试误用TestClient上下文，触发了应用lifespan初始化；已改成不运行lifespan的调用。不能声称初轮无共享库访问。随后独立READ ONLY事务核查从测试文件创建到核查时点：新增interrupted事件0、updated_at落在该窗口的文档0。未取得前后DDL快照，不能证明没有表结构访问或初始化尝试；没有因此回改任何共享数据 |

原始复测日志、只读核查及当前源码摘要保存在忽略目录data/source-change-reporting-20261023；公开[机器摘要](docs/acceptance/2026-10-23-source-change-reporting.json)不含原文、地址、人员或凭证。0次真实LLM/Embedding/OCR/MCP/重排请求，未重启共享服务、未改配置、未切分支/提交/推送/操作main；初轮lifespan例外如上，不归为隔离验收成功。

这关闭RAG内部已知原因误报，不能证明外层AI来源表/有效性调用和原文授权已接线。真实重排资源、独立业务标签、法宝外层调用和汇丰常驻部署/真实用户联调仍开放，整体goal保持active。

## 40. 10月24日追加复审：历史验证记录与当前代码的一致性核对

被指派核对仓库 `docs/` 下历史 RAG 材料与当前代码是否对得上。结论：**逐项引用可对上；真正对不上的是状态标注**——仓库级文档仍把已停止续写的材料当作现状依据，与模块 README/规划 6.1 的历史定位冲突。本轮只改标注与入口指向，不改任何历史证据原文。

| 检查 | 实际结果与边界 |
|---|---|
| 引用的测试模块是否还在 | 19 份记录中显式点名的模块全部存在且通过（2026-10-24 实跑）：`test_evidence_context` 11 项、`test_query_retrieval` 24 项、`test_web_context` 8 项、`test_answer_draft` 5 项、`test_answer_verification` 10 项、`test_request_cancellation` 9 项、`test_hybrid_retrieval` 3 项（1 项按配置跳过）。这是单元/契约回归，不是真实链路 |
| 引用的脚本是否还在 | `scripts/smoke-isolated-api.py`、`smoke-long-context.py`、`smoke-structured-answer.py`、`smoke-answer-verification.py`、`export-openapi.py`、`run-retrieval-evaluation.py` 与 `app/evaluation_runner.py` 均存在。存在只说明入口未失效，不说明其真实结果仍成立 |
| 明写的用例数是否对得上 | 第十五轮 `test_web_context` 8 项、第二轮 `test_hybrid_retrieval` 3 项、第九轮 `test_request_cancellation` 9 项与当前一致；第二十/二十一轮 `test_query_retrieval` 记 19/22 项，当前 24 项，为后续轮次新增，单调递增、无回退 |
| 机制代码抽查 | 第二十一轮声明的金额边界、千分位归一、币种/金额多值断言、`ambiguous_slots` 与服务端 `unknown_slots` 差集补全，均存在于 `app/query_plan.py`（`_normalized_numbers` 用 `Decimal` 且先做 NFKC）；文档与代码一致 |
| 对不上的部分 | ① `docs/RAG持续优化执行台账.md` 自称“执行中”；② `docs/README.md` 在“当前模块总览”下把台账与各轮记录列为现状依据，且缺第一轮、第十五轮及以后；③ `docs/Agentic-RAG优化规划.md` 写“完成状态以执行台账为准”；④ `docs/integration/接口与时序.md` 写“按最新模块台账执行”。四处都把已停在 R21 的台账指向为当前状态 |
| 截断范围 | 台账止于第 21 轮，模块流程验收报告已到第 39 节；台账记 199 项通过/13 项跳过是当时快照，本轮实跑为 317 项、27 项按配置跳过 |
| 第 37 节“定位丢失”是否仍成立 | 仍成立，且已定位到行号。RAG 侧完整：`postgres_engine.py:329-330`、`371-372` 为每条片段生成 `source_url=/api/v1/documents/{id}/source` 与 `reader_url=.../content?chunk_id=`，`answer_graph.py:421` 带入检索响应；片段 metadata 另含 `page`、`section`、`chunk_index` 与 `add_start_index` 产生的 `start_index`（`postgres_engine.py:169`），足以按页与字符偏移回定位。断点在主站：`code/backend/app/assistant_knowledge.py:123-135` 组装 evidence 时只保留 content/document_id/document_name/page/score/chunk_id/metadata，丢掉 `source_url` 与 `reader_url`；该文件的 `_KnowledgeEvidence`（20-28 行）本就 `extra='allow'`，字段是收到后未再传出。属 AI 助手模块，本轮未改 |
| 检索片段缺少 BBox | 检索引用不带 BBox，这是设计边界而非缺陷：逐页 `ocr_blocks[{text,score,box,poly}]` 由 `GET /api/v1/documents/{id}/quality` 提供，主站可据引用的 `page` 与该页块匹配高亮。补 BBox 需重建索引并重跑全库 Embedding，违反复用约束，本轮不做 |

修改：仅在上述四处补历史标注并改指当前权威入口（模块规划 6.1 与流程验收报告），台账头部说明其截至 R21、计数为历史快照。未删除或改写任何历史记录，未改其他会话文档，未改代码。

本轮验证方式为**文档–代码逐项核对 + 本地单元/契约回归**：`python -m unittest discover -s tests` 实跑 317 项、27 项跳过、全部通过（64.034 秒），未设 `HBCN_TEST_POSTGRES`，因此未访问共享 PostgreSQL、未调用模型、未跑真实链路。历史记录的“通过”仍只是各自环境下的机制证据，不因本次核对升级为业务质量或部署验收。
