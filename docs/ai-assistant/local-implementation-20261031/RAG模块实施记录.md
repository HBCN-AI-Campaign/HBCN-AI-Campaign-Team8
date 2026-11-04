# 助手个人知识库接口与实施记录（2026-10-31）

## 范围与当前结论

本地 `lfc`，起点 HEAD `b092f2f45b464ace40270b12f43fa437341f0f79`。前端负责人已确认本文接口；本会话只写后端 RAG 及适配、独占测试和本文档，不改前端、共享业务 models/schemas/迁移，不提交、不推送、不重启服务。

源码与离线检查已完成，真实个人 PG/上传/浏览器验收仍待集成负责人统一启动。没有真实 OCR、模型、embedding 调用，没有写汇丰 RDS 或既有公共 schema。不能把历史第 4 套平台问答截图记作本轮助手文件上传、去重或权限验收。

复用现有 FastAPI/httpx、SQLAlchemy、LangChain PGVectorStore、内容 SHA256 和入库 worker；不新增 Agent、审批前置或入库状态机。个人 namespace 是访问隔离，law/business_rules/project_design 是资料分类，两者分开。

## 已冻结主站 API

全部基于 `/api/assistant/v1/rag`，JWT 登录且 REVIEWER。服务凭证仅存在后端。错误保留 401/403/404/409/413/415/422/503；个人服务未配置/未确认隔离时 503，不回退公共资料库。

| 方法及路径 | 输入 | 返回与语义 |
| --- | --- | --- |
| GET `/documents` | 无 | `{engine,documents:Document[]}`，仅本人库；前端可据 name/scope/state 搜索筛选 |
| POST `/documents` | multipart `file,scope`，scope 为三种分类之一 | 202 `{document,created,status_url}`；created=false 复用旧任务，无自动重跑；status_url 是主站鉴权路径 |
| GET `/documents/{id}` | UUID | Document，真实状态轮询，document.id 即任务标识，没有独立 job_id |
| POST `/documents/{id}/retry` | 无 | 202 `{document,status_url}`；仅 failed 可重试，同 id；非 failed 为 409，异库/不存在 404 |
| PUT `/documents/{id}/retrieval` | `{enabled:boolean,expected_sha256:string}` | `{document}`；仅 ready 且内容版本一致可停启，否则 409；严格布尔值、SHA256 为 64 位小写十六进制 |
| GET `/documents/{id}/content?chunk_id=` | 文档与可选片段 UUID | `{document,pages,focus}`；校验片段归属；页码未知保持 null，不伪造 BBox |
| GET `/documents/{id}/source` | UUID | 鉴权原件，Cache-Control:no-store/nosniff/CSP sandbox；不存在或撤回 404 |
| GET `/documents/{id}/quality` | UUID | `{document,pages,notice}`，本人资料只读质量/解析视图，复用 content；不要求公共复核 Key、不执行质量批准 |
| POST `/retrievals` | `{query,scope,top_k}` | 原有 RetrievalResponse，强制 `sources:[knowledge_base],purpose:reference`；top_k 上游 1–8 |

停用是可逆检索开关，不调用 withdraw、不删除原件、不重新 OCR/embedding，不替代质量复核。停启在同一事务更新 provenance.retrieval_enabled、向量 searchable 和审计事件；检索发布前再次核对开关，已有检索候选不得在停用后作为当前有效证据发布。

## Document DTO

- `id,name,scope,sha256,state,stage`：字符串。**stage 不是数字或百分比**。
- `created_at,updated_at`：ISO 时间；`error:string|null`；`events:[{at,stage,label,...}]`，可据回执显示真实处理步骤。
- `size_bytes,chunk_count,section_count`：整数；`page_count:number|null`，仅实际解析页可得，不按文件类型猜页数。
- `retrieval_enabled:boolean`：用户是否允许该文件参与检索，默认 true；`retrievable:boolean`：开关允许且 state=ready 且 chunk_count>0。显示可检索性用 retrievable。
- `source_available:boolean`；`quality:object|null`；`source_coverage:object`：原件与解析证据限制原样保留，不宣称 OCR 准确率或原件完整性已被机械检查证明。
- `run:RUNNING|DONE|DONE_WITH_WARNINGS|FAILED`，`ingestion_status` 见下表。

| 状态 | ingestion_status | 可视反馈 |
| --- | --- | --- |
| queued/processing | processing | received→parsing→splitting→embedding→indexing，未知 stage 显示服务处理中 |
| ready | complete 或 ready_with_quality_warning | 已建索引；质量提示与可检索性分别显示 |
| quality_review | stored_with_quality_warning | 已保存，当前没有安全可检索页 |
| quarantined | stored_quarantined | 已保存但当前不能索引 |
| quality_rejected/withdrawn | 同名 | 不可视作完成可检索 |
| failed | failed | 展示 error 和失败重试；服务重启中断为 stage=interrupted |

停用后的 ready 文档仍是处理完成，retrieval_enabled=false/retrievable=false，不能伪造成处理失败。

## 去重、缓存与失败重试

Postgres documents 的既有唯一键 `(scope,sha256,embedding_model)` 位于该用户独立 schema 内。重复文件返回同 document.id、created=false；失败件重复上传也不隐式重试。不同用户不会通过去重回执得知他人的文件。

重试复用已有原件、通过摘要匹配的解析页及质量报告。个人库新增向量缓存，键包含 provider URL/model/dimensions/text SHA256；每批成功后原子保存，批次中断后只补缺失向量。缓存只保存向量，不保存文本或密钥；放在该用户 schema 对应私有原件目录下。默认公共引擎不启用这一新增磁盘缓存。实际 provider 调用仍待唯一收费窗口验收。

## 来源与问答隔离

RetrievalResponse 继续保留 `query,scope,sources,evidence_status,warnings,retrieval_rounds,stop_reason,missing,clarification_question,source_status,rerank_status,context_coverage,legal_applicability`。

Source：`citation,content,document_id,document_name,chunk_id,page:number|null,score:number|null,metadata,source_url,reader_url`。个人源 URL 由主站重建为 `/api/assistant/v1/rag/documents/{id}/source|content?chunk_id=...`，不使用上游任意外链，不把 token 或 namespace 暴露给浏览器。

`query_business_knowledge(query,*,top_k=6,user_id=None)` 已向 AI 模块交接：无 user_id 沿用公共 business_rules；有 user_id 查询本人库三类资料（scope=all），绝不回退共享库。AI 模块独占 service/evidence，按其确认方案仅“无任务、所有者、未共享”会话注入服务端 rag_user_id，内部身份不发送给 SDK；关联任务会话始终公共 business_rules。公共引用另提供只读 `/api/assistant/v1/rag/library/documents/{id}/source|content`，与个人路径分开，避免引用指向错误资料库。

## namespace 协议与存储

个人服务使用单独 `ASSISTANT_PERSONAL_RAG_BASE_URL` 与 `ASSISTANT_PERSONAL_RAG_TOKEN`，不复用 RAG_BASE_URL 的上传目标。后端以 HMAC(JWT_SECRET,固定域+真实用户 id) 生成 `u_<32hex>`，只通过服务端 `X-RAG-Namespace` 传递，不接受浏览器自选 namespace。

上传/读取/检索前先 GET `/api/v1/namespace`。要求 JSON contract=`personal-pg-v1` 且响应的 namespace 与协议头正确；旧服务即使忽略未知请求头返回 200，也不会收到后续上传。所有响应再次校验 namespace。RAG 实例显式 `RAG_PERSONAL_NAMESPACES_ENABLED=true` 才接受，且只接受正确 Bearer 服务凭证与 Postgres 引擎。

RAG 通过请求 ContextVar 将隔离身份传入同步线程池，按 `ragp_ + sha256(base_schema + ':' + namespace)[:40]` 选择 PG schema。documents/chunks/词法表及原件目录分别隔离，所有 document_id/chunk_id/质量/重试路径使用同一分区；不在查询后才过滤泄漏的数据。后台 worker 持有独立 engine/store，不依赖线程外全局可变设置。个人实例不允许无 namespace 回退公共 engine，启动不初始化默认公共 schema。两套底层 DB 连接池全用户共用，总连接上限为 2；业务库角色连接限额仍应由集成人员核对。

原件/向量缓存：`RAG_DATA_DIR/namespaces/<个人schema>/originals|embedding-cache`，位于仓库外私有运行目录，不放发布目录或公网静态目录。首次访问个人 schema 会将上次中断的入库任务标为 failed，等待显式重试，不自动重放 provider。该实例必须单实例运行。

## 实际目标、受控配置与启动

本轮只读已核实：

- 仓库 backend/.env 仍为 SQLite；不能当作个人 PG 的在线配置。
- 仓库 rag-service/.env 指向资源文件中的汇丰 RDS `team08/hbcn_rag`，该公共 schema 不用于本轮写入。
- 旧主站受控 backend.env 指向 `127.0.0.1:15432` 隧道下 `hbcn_dev_liufancong`，实际 `current_database=hbcn_dev_liufancong,current_schema=hbcn_business_dev`。根据《开发PG部署交付-20261030.md》，这是既有 ECS 的 PostgreSQL 16.15 个人开发库，不是 RDS；pgvector 0.6.0 包已安装，但本轮实际查到此个人数据库尚未启用 vector 扩展。
- 旧 RAG_BASE_URL `127.0.0.1:18321` 是远端 develop-rag 隧道，不能因为 localhost 就认为是个人库。
- 检查时 5173/8001 无 TCP 监听，8011/8090/18321 开放。本轮没有启动/停止这些服务。

已生成受控配置（不含凭证值的交接路径）：

`C:/Users/28462/AppData/Local/Packages/OpenAI.Codex_2p2nqsd0c76g0/LocalCache/Local/HBCN/dev-pg-20261030/personal-rag-20261031/rag-personal.env`

同目录 `backend-personal.env` 是主 API 要在原受控 backend.env **之后**加载的两项覆盖配置。上述实际路径由 Windows AppData 重定向得到；不得把配置内容复制到共享文档或 Git。RAG 指向个人库 hbcn_dev_liufancong、新 schema 派生前缀 assistant_personal_20261031、新私有 data 目录，预定本机端口 18322；尚未启动。

在主工作区，使用 `code/rag-service/.venv/Scripts/python.exe`：

```powershell
& './code/rag-service/.venv/Scripts/python.exe' './code/rag-service/scripts/personal_instance.py' check --config 'C:/Users/28462/AppData/Local/Packages/OpenAI.Codex_2p2nqsd0c76g0/LocalCache/Local/HBCN/dev-pg-20261030/personal-rag-20261031/rag-personal.env'
& './code/rag-service/.venv/Scripts/python.exe' './code/rag-service/scripts/personal_instance.py' run --config 'C:/Users/28462/AppData/Local/Packages/OpenAI.Codex_2p2nqsd0c76g0/LocalCache/Local/HBCN/dev-pg-20261030/personal-rag-20261031/rag-personal.env'
```

check 只读核对目标库与 pgvector；run 先检查再起回环服务，失败不创建 schema、不自行启用扩展。集成/基础设施负责人需先只在 **hbcn_dev_liufancong 个人库**启用 vector 扩展，不对 team08/hbcn_rag 或现有业务 schema 做迁移，不需新资源或重启既有 PG。扩展启用、统一启动及模型窗口属于待联调，不计通过。本脚本不执行管理员动作。

如需新建另一个私有配置目录，可使用脚本 prepare 子命令，明确传 `--backend-env`（个人库配置）、`--provider-env`（现有获准 provider 配置）、`--output-dir`（已有私有目录下新子目录）。脚本生成独立随机服务 token，不输出凭证，不覆盖已有配置、不启动服务、不写数据库。不得直接 uvicorn 读取仓库公共 .env 替代上述专用启动方式。

回退：由集成负责人停止独立 18322 进程，并移除 API 的两项个人覆盖配置即可；公共 RAG_BASE_URL 不改。保留专用 data 与新 schema 以便恢复，不删除原件、不清理公共或业务 schema。

## 获准代表资料与 SHA256

用户已允许第 4 套已编造材料和手册用于该案例。许可不自动扩展至共享公共 RAG。以下文件本轮重新计算摘要与历史一致；先离线读取，不重复整本 embedding。

根目录：`E:/2026_AgentStudy/Python_code/HBCN_AI_Campaign_Team8_Clever/汇丰竞赛8组共享文件夹/01_汇丰业务文件/`

| 相对路径 | SHA256 |
| --- | --- |
| 第四套/发票ENG.ver（已编造）.pdf | 150beea8a4bb14b61879cacd107b4b9ab8113215c756841838025cb99c984f22 |
| 第四套/提款指令（已编造）.pdf | c40b635e6a690b1f5bcf4640efe5f5fed3a6b4f8161722829ef388521416190f |
| 流贷等第一个文件夹/流动资金贷款操作手册V3.2.1(May2026).pdf | ccda4a8910c80f33dfaf55ef527adc51f09594ad0919e14d079d280f5e6e33a4 |

## 离线验证与待验收

- backend：`BUSINESS_EXECUTION_MODE=isolated_test,DATABASE_URL=sqlite:///:memory:` 下运行 `python -m unittest tests.test_assistant_personal_rag tests.test_assistant_rag_proxy tests.test_assistant_knowledge`，27 项通过。测试凭证/资料仅 fixture，所有 RAG HTTP 被 MockTransport 隔离。
- rag-service：`python -m unittest discover -s tests -p test_personal_namespace.py`，6 项通过。真实 ASGI/同步线程池并发身份绑定、非法/无权限 namespace 拒绝、无公共 engine 回退、原件目录分区与 SQLite 停启事务；不等于 PG 权限验收。
- `test_personal_embedding_cache.py`，3 项通过：重复片段缓存、model 变更失效、批次失败重试只补缺失、损坏/非法向量拒绝。provider 为 fixture，无真实费用。
- `test_postgres_backend.py` 26 项、`test_local_ingestion_contract.py` 7 项、`test_offline_quality_gate.py` 1 项均通过；均离线，不是目标 PG/浏览器验收。
- `git diff --check` 定向检查通过；database.py 有 Git 换行策略提示，不是检查失败。
- 最终联合复核：后端上述 27 项 + AI 模块拥有的 `test_assistant_rag_context.py` 2 项 + RAG 上述 43 项，共 72 项通过。测试执行期间禁止真实 httpx HTTP/AsyncHTTP 传输，两进程 `real_http_attempts=0`；不是用真实模型做的验收。
- 专用启动脚本 check 已实际执行，只读连到个人开发库后明确报告未启用 pgvector，按设计停止；未启动 RAG、未执行 DDL。版本文件清单见同目录 `rag-files.sha256.json`，不包含秘密配置或他人源码变更。

待独立验收：目标库启用 pgvector 后，实际双身份上传/查状态、文件 SHA 去重、失败重试、停用后检索排除/启用后恢复、原件/片段归属拒绝、真实SDK引用打开；收费 embedding/检索须等架构评测释放窗口。不得把未执行/跳过项记通过。

## 2026-11-01 个人知识库目录加载恢复

个人PG隧道恢复后目录仍503：真实async连接池继承业务角色search_path，无法解析public.vector。仅在个人RAG连接池设置pg_catalog,public，未改共享实例或全库/角色默认值。离线回归8项通过；AI模块调试统一重启后，本会话独立验证18322、8001、5173三个真实目录均200且为正常空库。仅当前QA个人schema补齐chunks_v1，原documents仍0行。无上传/模型/OCR/Embedding；KB01及实际问答仍未验收。详见[RAG目录503定位与修复](RAG目录503定位与修复-20261101.md)及[RAG目录修复接口证据](RAG目录修复接口证据-20261101.json)。
