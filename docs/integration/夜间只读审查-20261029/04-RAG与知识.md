# RAG 与知识：夜间只读审查

审查日期：2026-10-30（北京时间）；目录名沿用派工指定的 20261029。仅方案交付，未实施。

## 优先看这五件事

1. **P1 / RAG-01：失败、隔离、撤回被前端归为“处理中”，失败重试没有主站入口。** 这是用户无法判断资料到底入库没有的直接原因之一。
2. **P1 / RAG-02：多选 N 个文件会发出 N² 次上传请求。** 数据库已有内容去重，不能声称会建立 N² 份索引；但网络、内存和队列压力是真实代码路径。
3. **P1 / RAG-03：上传默认 law，AI 的 rag_search 却固定 business_rules。** 页面能选范围不代表聊天/审核能查到刚上传的本地法规。
4. **P1 / RAG-04：主站“原文”窗口展示的仍是解析文字；直查结果没有引用回查按钮。** 后端已有原件与 focus 接口，优先接通它们。
5. **P2 / RAG-07：主站直查使用内层理解/覆盖检查图，AI 工具则用简单 query。** 建议先修功能，再比较直接检索和现有图；不要用新 Agent、人工批准或关闭 AI 检索解决接线问题。

检查范围：当前主目录 RAG PostgreSQL 服务入口、内容去重/恢复/撤回、查询与图编排、后端代理及知识适配、runtime 的共享工具、主站入库和直查展示、相关测试源码与历史报告。今晚没有执行任何测试、导入应用模块、数据库查询、接口调用、上传、检索、OCR、模型调用、浏览器操作或云端操作。

未验证限制：部署 SHA、运行环境变量、网关大小限制、真实知识库存、云日志、当前红测试数量、真实流程均未读取/复测。云端证据由服务器管理统一提供。以下“代码缺陷”是静态控制流已确认，不代表已在当前网站运行复现。

## 环境和版本证据

- 主目录：E:/2026_AgentStudy/HBCN-AI-Campaign-Team8；分支 lfc；HEAD d73acf32d36457b3a39e4707b4394f1abdf00180。
- 初始 git status --short 计数 201 条，有已跟踪修改及大量未跟踪源码/资料。分析对象是此目录当前工作区，不能将结论标为“纯 HEAD 已发布”。
- code/assistant-runtime/src/index.ts 有既存未提交修改；本报告使用其当前内容。RAG 服务相关 dirty 项初步为文档修改，不能由此推断全部依赖未变化。
- RAG app/version.py：服务 0.5.3 / HTTP 契约 1.3.3。旧 0ec542b、8012/8127/18130 仅是历史基线或端口，不能当当前网站状态。
- 适用规范：根 AGENTS.md、docs/integration/用户意图与托管执行准则.md；无适用的模块级 AGENTS。今晚派工覆盖历史开发/测试授权：仅允许写本报告。
- 历史证据：docs/rag-service/公开文件与MCP真实验收-20261027.md:3、:46 记载独立 1cd555a 服务的公开 PDF 和 MCP 真实调用；不能证明当前页面。docs/rag-service/RAG模块评估与选型复核-20261028.md:33 记载旧套件 334 项、36 失败、10 错误、20 跳过；这是“历史故障当前待验证”，今晚没有重跑，更不能宣称当前仍有相同 46 项红测试。

### 只读哈希快照（SHA-256）

哈希在入口追踪阶段读取，报告收尾再次核对；只读内容，没有导入 Python/Node 应用。下面路径均相对主目录。

| 文件 | SHA-256 |
|---|---|
| AGENTS.md | AA1FBF6F32A7B135621238D0491C36357F21F148204025667D3808C2F943EA6A |
| code/rag-service/app/main.py | ABFD8F3A1900D1F3387A1B4D259C335F8FF75F52E67795B77CD6F6B31C5F415F |
| code/rag-service/app/backend_api.py | 0F85A0C20965C7BF8F0AA4BB0BBF45F8B22B48238C34FE123297B8AE0C38EB69 |
| code/rag-service/app/document_store.py | 600ADD413593A841DAC9D24926E4D438A716E383CA46B78B1FE547FA050D1AEC |
| code/rag-service/app/postgres_engine.py | 56A986B74FEFF787D430B4F99B9495D8839D71FE215A7D42FE0445889A7B893B |
| code/rag-service/app/answer_graph.py | BC939DDB1049A76A2FEA79D6341FF3381249752F693FCB9218D11C128D96E663 |
| code/rag-service/app/graph_transport.py | 354AEE6F40882D011D969EE116AD8B74BB1D1BC8E8796461D2BDAF7E210FC952 |
| code/rag-service/app/config.py | C7928ADCC23DD73164FFB198844FAAB6BAAB2702331C21E79968D0F7FEE2625B |
| code/backend/app/routers/assistant_rag.py | BEEF091F58DBB837D46EED5F987D1D699778C17D66FF3849A2EE940B3270437D |
| code/backend/app/assistant_readiness.py | CD8160DF9B1A39A288215B9A3DC40BC5931412D15F5B8A5B84DD14701620F5AC |
| code/backend/app/assistant_knowledge.py | BB88EE4ACB07BEDDF43EC2D9CF2A5FC758E317597DF272D8562EB88C414D3EE6 |
| code/assistant-runtime/src/index.ts | 0D84E5E439DED7E62E7AB6C4E6541130B0B4F0601D5FE4656F567512DF8CAE78 |
| code/frontend/src/views/AssistantView.tsx | 4B030098A6ADB44D0A74F788613F6896601EEC4876A89A2BD979053D09ACAC30 |
| code/frontend/src/assistant/ragApi.ts | FD593E5D06C449A1994DEA575EB4FBA5AA8ADB9845C4565845C928ED40612D9D |

## 三轮审查记录

### 第一轮：沿真实入口追代码

- 入库：AssistantView 的 Upload.beforeUpload → addFiles → ragApi.upload → 主后端 POST /api/assistant/v1/rag/documents → RAG POST /api/v1/ingestions → PostgresEngine.submit → DocumentStore.create → 线程池 process。
- 页面检索：ragApi.retrieval → 后端 /rag/retrievals → RAG /retrievals → understand/retrieve/assess/generate（只返回证据，不做最终答复生成）。
- AI 检索：runtime 的聊天/审核共同注册 rag_search → POST /api/v1/query → pgvector → 截取 passages 返回模型。backend assistant_knowledge 还有独立的 business_rules 增强检索适配。
- 回查：RAG /content?chunk_id 校验片段归属，/source 读取鉴权原件；主站 ReviewModal 未调用 source。
- 状态：queued/processing/ready/failed/quarantined/withdrawn/quality_review 等服务状态被主站压成三类。

### 第二轮：反例、调用方与历史修复核对

- DocumentStore 使用 scope+sha256+embedding_model 唯一约束与 ON CONFLICT DO NOTHING，PostgresEngine.submit 对 created=false 不再投递 job；因此“多选重复请求必定重复 Embedding”是误报。
- retry 加行锁，只接受 failed；withdraw 与发布共用文档锁并撤掉 searchable，content 校验 chunk/document 归属；没有证据说当前完全没有去重、恢复或撤回保护。
- /health 快探测已替代页面深 /ready，不能重报“页面仍以深 ready 判连接”。但 /health 不校验服务 token，快探测通过只说明服务/协议可达，不代表 token 已获授权；受保护操作仍会返回 401。
- runtime 的 business/chat 均有工具授权；不能恢复历史 business 禁检索限制。问题是工具 scope 固定，不是没有工具。
- 主站已有 /source 代理和 ragApi.source；普通任务引用已有 PdfSourceViewer。这并不意味着知识库窗口已使用原件。
- 前端现有列表真实性测试覆盖列表格式/网络失败，未覆盖全部文档终态；runtime 集成测试显式期待 business_rules（runtime.integration.test.ts:371），会把旧范围行为固定下来。
- recover_interrupted 明确把排队/处理中标失败而非自动重放，测试 test_ingestion_recovery.py 也按此约定；先接显式恢复入口，不立即引入完整队列平台。
- 质量模块 document_quality.py:74 允许 include_with_warning，不是所有未经人工批准的 OCR 都不能检索；不建议粗暴删除全部质量/权限/来源检查。

### 第三轮：官方资料与方案取舍

核查了 Ant Design 上传文档及本地 rc-upload 实现、FastAPI UploadFile、PostgreSQL ON CONFLICT、HTTPX timeout、LangChain 的检索架构与 LangGraph 示例。成熟做法支持复用现有唯一约束和文件接口，也支持由外层 AI 自行决定检索；并不要求普通直查必须套一层 Agent。研究没有安装依赖、下载项目或操作浏览器。

内置 web 工具首次返回 404，随后改用可用的搜索/抓取工具访问官方文档；研究只读公网文档，不访问业务系统。以下引用只支持框架语义，不作为本项目已运行证据。

## 明日可逐条实施清单

### RAG-01：失败与撤回被画成处理中，恢复入口缺失

- 证据等级：**已证实代码缺陷**（状态映射）；重复上传不能恢复 failed 是当前接口行为，缺少主站 retry 是接线缺口。
- 环境/调用链：上述主目录工作区；AssistantView.tsx:24、:33、:85、:98；postgres_engine.py:98、:112；document_store.py:270；backend_api.py:182。failed/quarantined/withdrawn 进入默认 processing，随后持续轮询。后端代理没有 retry 路由，前端 ragApi 也没有 retry。
- 触发与影响：解析失败、服务重启中断、文档隔离/撤回，用户仍看“文件已接收/处理中”，错误 reason 不在 processing 分支显示；同件重传只拿回旧 failed，不重新处理。
- 优先级：**P1**，直接阻断用户理解入库结果和恢复。建议：**明天优先**；性质：**必要修复＋必要加法**（只补现有 retry 接线）。
- 根因：三态 UI 丢失服务终态；没有将既有恢复接口接入页面。
- 最小方案：显式映射成功、警告、失败、隔离、撤回、未知状态，保留后端 error/events；仅 queued/processing 轮询。接现有 failed-only retry，展示同件去重结果，不自动重试或复活撤回。
- 替代/保持现状：仅改文案可止误导，但恢复仍需运维，不满足自主导入；上完整队列改造暂缓。
- 影响/兼容：RAG UI、主后端代理；保留原始状态并兼容已有成功分支；不改数据库 schema、审批政策及自动重放语义。
- 工作量：**中**，状态与权限回归较多；无业务依赖代码不确定性较低。
- 验收（仅设计未运行）：每个终态准确呈现且停止轮询；failed 有原因和一次 retry；重复 ready 不新增 job；failed 重传明确“已有失败记录”；withdrawn 不能恢复；401/503 不显示成功。
- 给实施 AI：只修改 RAG 状态映射、ragApi 和 proxy 的 failed retry 接线及针对性测试。复用 RAG 原有行锁与状态契约，禁止新增人工批准、自动重放/重建索引、放松撤回校验。先用隔离 fixture 覆盖终态/重复/并发点击，获准后再做一份真实资料页面验收；完成标准是失败可见且可安全恢复，不能以 HTTP202 代替入库成功。
- 外部调研：[PostgreSQL INSERT](https://www.postgresql.org/docs/current/sql-insert.html) 说明唯一冲突处理；适用原因是保留已有幂等机制，将状态恢复从去重中分离。

### RAG-02：多选上传回调将整批重复提交

- 证据等级：**已证实代码缺陷**。
- 环境/证据：AssistantView.tsx:92—98，beforeUpload(_file, files) 每次 addFiles(files)，addFiles 再遍历整批；本机 node_modules/rc-upload/es/AjaxUploader.js:174、:179、:217 对每个文件调用 beforeUpload(file, fileList)。
- 触发与影响：选择 N 个文件触发 N 次批量遍历，N² 个请求；队列和内存被浪费，可能收到队列满。数据库去重仍有效，不能推断 N² 个索引或收费次数。
- 优先级：**P1**，批量导入正常操作即可触发。建议：**明天优先**；性质：**减法/必要修复**。
- 根因：把逐文件回调误当整批回调。
- 最小方案：每次只处理当前 file，保留批量选择；将成功/失败反馈按文件归并。替代方案：只从单一批次入口提交并按 uid 去重，但实现更复杂；保持现状成本随 N² 增长。
- 影响/兼容：前端上传；不改变后端幂等键、不合并不同 scope、不增加批准步骤。
- 工作量：**小**，本地依赖语义已核对。
- 验收（仅设计）：选 1/3/10 个文件请求恰为 1/3/10；同名不同内容均上传；单个失败不重传其他文件；第二次主动选择仍可得到服务去重结果。
- 给实施 AI：仅修 RAG Upload 的回调粒度并加事件级测试，禁止改索引、收费依赖、数据库去重策略。测试真实逐文件 beforeUpload 语义，不能只手动调用 addFiles。完成标准是每次选择每件只提交一次且失败逐件展示。
- 外部调研：[Ant Design Upload](https://ant.design/components/upload/) 的 beforeUpload(file,fileList) 与手动上传说明；本机 rc-upload 源码提供当前安装版本的直接佐证。

### RAG-03：本地法规的入库范围与 AI 查询范围不一致

- 证据等级：**已证实代码缺陷**（针对“上传法规后聊天/审核能查询”的用户目标）。
- 环境/证据：AssistantView.tsx:60 上传默认 law；assistant-runtime/src/index.ts:212—235 的工具 schema 没有 scope，固定 business_rules；backend assistant_knowledge.py:33、:46、:73 也仅支持 business_rules。RAG main.py:248、:296 实际支持 law。
- 触发与影响：法规以 law 入库，AI 调 rag_search 无法命中这份 law 文档；外部 MCP 可另找法规，但不能替代用户上传版本和本地引用。
- 优先级：**P1**，用户最核心导入→提问目标断开。建议：**明天优先**；性质：**必要修复**。
- 根因：页面 scope 修复没有贯穿 AI 工具；历史内部制度专用适配沿用。
- 最小方案：为共享工具补受约束 scope，兼容旧默认 business_rules；描述明确内部法规选 law，保留聊天/审核同能力。先核实 assistant_knowledge 的调用语义，别直接把所有旧业务查询改 all。可选统一业务知识搜索覆盖 law+business_rules，但须明确返回范围与授权，不能把 project_design 混入业务依据。
- 替代/保持现状：将所有法规塞回 business_rules 会污染归属，不建议；只用 MCP 不解决本地文件问答。
- 影响/兼容：runtime 工具 schema/调用记录、后端知识适配和测试；严格保持服务 token 在后端，禁止把资料类别当用户权限。
- 工作量：**中**，需核对两类消费方，但无需重建索引。
- 验收（仅设计）：两个 scope 的隔离资料；聊天和业务审核同样可选 law 命中本地法规；旧不传 scope 行为不变；project_design 不被隐式纳入；scope 无效显式错误。
- 给实施 AI：修共享 rag_search 的范围能力与必要消费方，保留现有SDK和工具权限。不得重建索引、搬移资料、关闭业务工具或新增人工点名。先隔离请求捕获断言 scope，再经获准真实文件复验；完成标准是用户上传到 law 的资料能由聊天/审核检索并回查原文。
- 外部调研：[LangChain 检索架构](https://docs.langchain.com/oss/python/deepagents/retrieval.md) 说明 agent 可通过检索工具自主调用；适用原因是修工具输入能力，不新建 Agent。

### RAG-04：“原文”实际是解析文字，检索引用没有接回原件

- 证据等级：**已证实代码缺陷**（用户可见原文语义与实现不符、回查接线缺失）。
- 环境/证据：AssistantView.tsx:40—54 两栏都来自 content/quality.pages.text；:469 直查结果只显示名称和 content，不显示页码/回查操作。ragApi.ts 有 source 但此窗口未用；backend_api.py:269、:283、postgres_engine.py:403 已有 chunk focus 和 PDF 原件接口。
- 触发与影响：用户点“浏览原文”看到 OCR/解析文本，不能核对 OCR 漏字；点检索结果无法直接定位该原件页/片段。不是后端没有保存原件。
- 优先级：**P1**，引用可信回查是主要交付。建议：**明天优先**；性质：**必要修复**。
- 根因：占位式文字对照保留了“原文”标签，已有接口没有被消费。
- 最小方案：受鉴权取得 Blob，复用成熟 PDF viewer 展示原件；按真实 page 定位，没有 BBox 就不画框；content 支持 chunk_id，并保留已校验 focus。非 PDF 明确下载/不支持预览，解析文本明确标识。
- 替代/保持现状：先加“下载原件+页码”是小交付；保留两栏同文字会继续误导，不建议。
- 影响/兼容：前端组件/ragApi；后端已有代理可复用；避免直接打开 RAG URL 导致 token/同源问题，销毁 objectURL。
- 工作量：**中**，viewer Blob 支持需核对，不能强行把知识库 URL冒充任务 pdf_file。
- 验收（仅设计）：原件与上传摘要一致；OCR 故意错字时左栏仍见真实 PDF；第2页引用定位第2页；跨文档 chunk 拒绝；缺页码不伪造；401/404/撤回不回退示例。
- 给实施 AI：仅接知识库原件预览、页码与片段回查，复用现有文件权限和 PDF 组件，禁止生成 BBox、静态公开原件或放宽鉴权。隔离 UI/API 测试后，获准时用一份真实 PDF 走上传查询回查。完成标准是“原文”来自原始文件字节而非同一份 OCR 文字。
- 外部调研：[FastAPI Request Files](https://fastapi.tiangolo.com/tutorial/request-files/) 说明文件流与元数据；适用原因是原文件和解析文字应区别处理。具体页面缺陷以本地调用链为证。

### RAG-05：适配层会把格式异常变成未处理异常，协议防线也不一致

- 证据等级：**已证实代码缺陷**（异常解析）；协议版本不一致为**合理风险**。
- 环境/证据：assistant_rag.py:44—46 对 JSON 错误体直接 .json().get；所有成功体也直接 .json()。runtime index.ts:239—240 将缺 evidence 的成功体当空列表；assistant_knowledge.py:81 则校验版本及结构。readiness.py:107—114 只验证 /health 的服务与版本。
- 触发与影响：上游返回标为 JSON 的无效正文/数组错误体会触发 ValueError/AttributeError，用户丢失原来的上游错误；200错误形状可能在 runtime 变成“无证据”。token 错时 /health 仍可能显示接入启用，直到受保护操作报401；这是快探测语义边界，不是授权被绕过。
- 优先级：**P2**，常规成功路径不阻断，故障时容易再次误诊。建议：**明天优先（排在四项P1之后）**；性质：**必要修复**。
- 根因：各消费方各写简化解析/错误处理，契约检查不一致。
- 最小方案：安全解析上游错误，保留合法HTTP状态，格式异常转明确502；列表/检索结构做最小契约校验。版本校验复用现有逻辑；连接提示说明仅探活，受保护操作失败据实显示，不恢复慢深检查。
- 替代/保持现状：只改错误提示不能消除异常；全量重写代理/统一网关过大，暂缓。
- 影响/兼容：proxy、runtime；避免把上游 traceback/密钥/原文放入错误；保留现有503和401语义。
- 工作量：**小至中**，runtime 与 Python 适配分别验证。
- 验收（仅设计）：JSON字符串/数组、无效JSON、HTML 502、200缺字段、401、超时和契约版本缺失；均不能变成空库成功或泄露响应正文。
- 给实施 AI：只修 RAG 适配错误与最小契约校验，保留接口成功字段和权限。用 MockTransport/隔离fetch fixture 验证上述错误，不调用模型。完成标准是依赖失败、协议不符、空证据三种情况可区分，不回退假成功。
- 外部调研：[HTTPX Timeouts](https://www.python-httpx.org/advanced/timeouts/) 区分连接/读/写/池超时；用于保持超时分类，不把 timeout=300 当300秒总预算，也不单凭30秒与240秒数字差就报当前超时bug。

### RAG-06：主站代理完整读入上传文件，绕过了 RAG 边界前的内存保护

- 证据等级：**合理风险**；无当前OOM/网关绕过的运行证据。
- 环境/证据：assistant_rag.py:64 无大小参数 file.read；RAG backend_api.py:143—149 才按 MAX_UPLOAD_BYTES+1 限制（默认50MiB）；代理已经先读完整内容再转发。
- 触发与影响：较大或并发文件到达主后端，内存先被分配，之后 RAG 才拒绝。已有网关限制可能缓解，今晚未查部署，不声称公网可无限上传。
- 优先级：**P2**，与RAG-02重复请求叠加，但运行暴露未证实。建议：**后续；若服务器确认无body限制则明天接着做**；性质：**必要修复**。
- 根因：最外适配层没有复用资源限制。
- 最小方案：与上游统一的上传上限，按上限+1读取并返回413、及时close；前端提示仅作体验不作保护。替代：流式转发能降低拷贝但更复杂，先不做；保持现状依赖网关保护。
- 影响/兼容：后端资源配置/代理，不增业务门槛；同一文件不应一层允许另一层无说明拒绝。
- 工作量：**小至中**，不确定性为实际网关/部署上限。
- 验收（仅设计）：上限-1/等于/上限+1、无Content-Length、并发、空文件；拒绝文件不转发，正常小文件不变。
- 给实施 AI：先核对服务器提供的body上限与当前RAG能力，修最外代理的有界读取和错误；禁止读取真实资料或改网关直到获准。隔离流模拟验证413且无上游调用，完成标准为后端不再无界读取。
- 外部调研：[FastAPI UploadFile](https://fastapi.tiangolo.com/tutorial/request-files/) 解释 spool 与 read(size)，适用原因是使用UploadFile并不意味着无参read不会把内容载入内存。

### RAG-07：直查候选与模型覆盖判断耦合，可做减法但应先对照

- 证据等级：**优化或创新建议**；“模型格式错误时supported_evidence清空”是已确认控制流，但不是已经证明业务判断错误。
- 环境/证据：answer_graph.py:294—359、:377—382、:488—498；主站 /retrievals 用内层graph；runtime :232 用简单query。invalid_assessment 返回空 supported_evidence，证据型结果可能丢失已召回候选。GraphRun 保留容量直到线程收尾，已有取消/预算，不能重报“无任何上限”。
- 触发与影响：检索已成功但覆盖检查不可用/格式异常，直查用户看不到候选；外层AI本就能判断是否补检索，内层再评估增加延迟与故障点。没有基准，不断言简单query质量一定更好。
- 优先级：**P2**；建议：**后续（先做P1）**；性质：**减法**。
- 根因：证据展示和“是否足够生成结论”共用结果集合。
- 最小方案：先明确 candidates 与足够回答状态分离，失败时保留经当前来源/权限核查的候选并写未评估；评估普通“查资料”是否走已有query，而增强检索保留显式入口。不得借此把模型未核实片段标成可靠结论。
- 替代/保持现状：维持图可保留复杂问题补查；只优化提示能降低误解但无法消除耦合。不上第二套Agent、不替换pgvector、不默认新增rerank。
- 影响/兼容：RAG响应契约/主站消费；不可静默改变sources含义，优先兼容加候选字段或明确直查模式；不能移除撤回、授权、原文归属校验。
- 工作量：**中**，验收成本高于改代码成本，依赖代表性问题集。
- 验收（仅设计）：已召回但assessment异常、零候选、来源撤回、局部失败、复杂补查问题；比较召回、页码正确性、调用数和耗时，不以sources非空视为证据充分。
- 给实施 AI：先给兼容契约与对照方案，用户批准后再最小实施候选/判断解耦。不得关闭聊天/审核AI工具，不新增语义批准阈值或人工前置。先离线边界测试，获准后固定样本对照；完成标准是故障不吞合法候选且状态真实，不能只报性能更快。
- 外部调研：[LangChain Retrieval](https://docs.langchain.com/oss/python/deepagents/retrieval.md)、[LangGraph Agentic RAG](https://docs.langchain.com/oss/python/langgraph/agentic-rag.md)；前者列不同架构取舍，后者示范改写/相关性路由。其示例不构成本项目必须复制所有节点的理由。

### RAG-08：术语与领域知识使用现有归属，暂不建第二套知识平台

- 证据等级：**优化或创新建议**（唯一创新项）。
- 环境/证据：docs/RAG实施规划.md:82 原有 business-rules 包含规则和术语；当前 main.py:248/后台scope为business_rules/project_design/law，未见必须新建术语服务的现有需求。该旧规划只用于说明来源，不能作当前上线证据。
- 触发与价值：用户询问贷款缩写/中英文术语，需要解释和原始出处，而不是多上传一份就再建一套库。
- 优先级：**P3**；建议：**后续**；性质：**非必要加法（有界小功能）**，当前不抢P1。
- 根因：资料用途与检索范围容易混为独立服务；术语译名也容易被提升为业务规则。
- 最小方案：内部术语/银行操作口径放business_rules；法律规范放law；开发设计放project_design。术语出处作为文档/页码保留，小规模同义词作为可审阅资料，不自动等同法律事实。已有任务原件/FOL仍走任务授权工具，不复制进共享知识库。
- 替代/保持现状：先只用普通有来源文档即可；独立词典库/知识图谱/自动同义词扩展均不建议现在做。歧义词展示上下文，不自动全局替换金额、币种、主体或产品。
- 影响/兼容：资料整理/工具描述，可能少量元数据；无需新增scope/索引/向量库，不改变资料权限。
- 工作量：**小（样例）/中（整理）**；维护与业务词义核对成本大于技术成本。
- 验收（仅设计）：相同缩写在不同上下文不混义；译名不改数字/币种；说明能回原文；术语解释不当审批结论；检索不到据实回答。
- 给实施 AI：先用已授权现有资料给出10个术语样例和来源映射，不自动上传，不新建服务，不改业务判断；批准后才接现有知识范围。完成标准是有来源的解释和归属清楚，维护成本可控，不以词表替代法规或模型自主分析。
- 外部调研：[LangChain Retrieval](https://docs.langchain.com/oss/python/deepagents/retrieval.md) 表明检索工具可服务不同知识来源；适用原因是复用工具接口，而非再造独立Agent/数据库。

## 权限、存储与历史红测：不凑成阻断Bug

- 主站proxy要求REVIEWER，RAG服务token服务端保存；RAG API 全局鉴权，task_documents 在 query 明确501，而不是无任务权限就放行。共享资料无逐用户归属是当前团队共享设计；没有租户隔离需求证据，不认定为越权漏洞。若日后加入客户/FOL等私密材料，再单独设计任务/租户授权，不能今天以全禁AI检索补权限。
- 质量复核的principal范围校验与三摘要绑定应保留；主站只有读取quality，不暴露写复核。不要为“按钮可点”直接把操作员权力复制给所有用户。
- 文件落库后再保存原件存在异常窗口，单worker重启会失败未完任务；这些是已知部署/恢复风险。先把RAG-01反馈/重试补齐，再由服务器管理提供磁盘/备份/实例数证据；不今晚迁移队列、重建索引或把失败重传自动恢复当成幂等的必然行为。
- 当前无实时服务/云端发布证明。历史套件红测仅列验证缺口，明日先固定版本再选择与本报告缺陷相关的隔离测试；不把未跑测试写通过，也不为修红测删除业务能力。

## 实施排序和完成边界

建议独立交付顺序：RAG-02（小）→ RAG-01 → RAG-03 → RAG-04 → RAG-05；RAG-06依服务器证据决定；RAG-07对照后决定；RAG-08暂缓。这些可逐条交AI，不要求大一统重构或先换底座。

今晚仅形成方案。后续真正实施时，局部离线验证、真实服务调用、真实文件页面验收要分别记录；最终用户目标仍为“导入一本授权法规资料，看到真实处理结果，聊天/直查能找到它并打开引用原件”。

## 收尾自查

- 本轮实际写入仅：E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/docs/integration/夜间只读审查-20261029/04-RAG与知识.md。
- 未修改源码、测试、配置、数据库或共享总表；未commit/merge/push/deploy；未切分支/建worktree；未启停服务；未执行测试、模型、OCR、检索或浏览器操作；未发消息给其他会话；无云端写入。
- 收尾只读复核：上述14个文件SHA-256全部与快照相同，HEAD仍为d73acf32d36457b3a39e4707b4394f1abdf00180。报告为新增未跟踪文件。静态检查确认8项均包含证据、方案、未运行验收设计和实施提示词；本轮没有运行任何功能测试。报告已交付即停，不自行实施。

**Takeaway：今晚发现并核实的是接线/状态/回查缺口；先修四项P1，再做兼容健壮性与架构减法。没有执行测试，也没有宣称当前网站验收通过。**

