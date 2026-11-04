# I09 公共召回至本地 assessment 最小验收准备

2026-11-04。本轮完成只读规划、一个执行入口及短输入 manifest；仅运行 AST/摘要与 prepared-only 校验，公共请求=0、模型=0、Embedding=0、SQL=0、服务启动=0。旧单 assessment 脚本、manifest、真实回执、源码及公共配置未改。

## 选择现有公共 HTTP，避免影子 RAG 写副作用

最小链是：公共 18321 `/api/v1/query` 的真实候选 → 公共原件/正文核对 → 本地既有 machine-runtime tools → 现有 `assess_context` → 保存选中原文、coverage 和失败诊断。不开第二个 RAG HTTP 服务，不直连 PG，不创建 namespace/schema，不注入历史 Excel 内容冒充召回。

直接启动现有 PG RAG 不满足本轮只读边界：`app/main.py:lifespan` 会调用 `recover_interrupted`；`DocumentStore.__init__` 无条件执行 `CREATE SCHEMA IF NOT EXISTS`/`metadata.create_all`，`PostgresEngine.__init__` 还可能建向量表/HNSW，个人 namespace 初始化也会恢复任务。只设置 `--lifespan off` 仍无法消除构造器 DDL，设置只读事务则会使这些语句失败。因此本准备不选 PG 影子进程，也不通过改权限、复制库或移除业务检查来绕开。

实际历史部署/迁移证据将 18321 绑定到 `hbcn_rag_develop`，RAG release 为 `d73acf32d36457b3a39e4707b4394f1abdf00180`，11 文档/78 向量/78 词法记录。11-04 前轮只读核实了该运行目录及源码身份；本轮没有新 SSH/SQL，也不把历史 schema 当成重新查询的现状。公共 `/health` 不披露数据库 schema，不能凭服务版本反推新的数据库核查已完成。不得套用 `hbcn_rag`、preview 或个人 schema 的另一份 document_id。

## 输入、授权、版本

既有 `docs/knowledge-base-manifest.md`、`app/manifest.py`、实际导入及 develop 发布记录支持这批 Team8 公共业务资料用途；当前用户指令授权准备真实公共召回验证。调用仍用已核 `dev-pg-20261030/backend.env` 的 18321/token，限定 `business_rules`、top_k=3、无个人 namespace，不改质量/授权/数据状态。白名单和服务 token 不扩展为任意外部披露授权；本轮不发送资料。

问题沿用：同一币种下，支付指令的加总金额与提款金额应满足什么关系？请依据共享业务资料说明并引用来源。

QA 预期历史身份（不注入检索问题/模型答案）：document_id=`e1433f17-d1e2-4089-bfc1-9ffe9c050e8f`，原件 SHA256=`69787e4511feeaad3ae5c3ca879f85f02369e8a777da58ff946068c0457ed8bb`。只有公共实际候选含该 ID 才继续本次目标验收；缺失时原样保存候选/warnings，0 模型结束，不换库、改 query 或灌原文。该检查只是本次验收目标，不新增网站业务白名单。

随后从该实际公共来源下载一次 `/documents/{id}/source`，独立核对原件字节摘要；候选完整传递，不补查已知条目代替召回。通过 `/documents/{id}/content?chunk_id=...` 核对真实父片段与文档状态，保留返回的质量待核实记录。输入原文完全来自本次公共响应；仅在副本 metadata 中明标“QA范围：历史入库资料，现时效力未核实”，原始响应另存不改。当前共享近名文件 SHA 不同，不能将历史版本当现行规则。

## 可运行准备与运行前条件

私有目录：`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/i09-public-recall-assessment-01a1966c-v1/`。

- `run_public_recall_assessment.py`，14,293 字节，SHA256 `e559a484597fe9cfa711b16ff5500b8a4fed29b4d7ffc4ecbf2a72527c30f1a4`。
- `input-manifest.json`，10,135 字节，SHA256 `d5d821072ea27a7490d782beb4952641abb5148fe9c59b40aae86be15ddc8284`。

38 个必要文件摘要已绑定并只读核过：本入口、公共配置来源、历史授权/发布记录、旧原件、既有 SDK 实现/四阶段、已成功的单 assessment 真实回执及控制脚本、Bun/Python/模型配置来源。原单 assessment 真实回执是 14.546 秒、一次 provider、selected_count=1，实际 usage=1825 tokens；它证明 tools 接缝，不证明公共召回。本轮没有重复该调用。

默认执行只验证上述绑定并输出 prepared_only，不导入业务执行链或请求服务。只有显式 `--execute` 才预留一次性标记；不自动重试/删除标记。

QA 需在自己独占的 Windows Job 内，沿已有 Bun 源码入口和现存 node_modules 启动既有 machine-runtime；复用已审进程清理控制，无须构建或安装。实际 Bun 为 `C:/Users/28462/AppData/Local/Programs/Bun/bun.exe`，参数 `--no-install --no-env-file`，入口 `E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/rag-service/machine-runtime/src/server.ts`。仅向子进程注入受控模型三字段及 tools、本地 token、host=127.0.0.1、port=0、并发1、阶段超时90000ms；不继承公共 PG 配置，不修改来源 env。QA 将本次 token 保存至其私有临时资源文件供本入口读取；不把 token 放命令行或记录。此入口不拥有进程，由 QA 外层负责总时限及机器服务清理。

机器健康必须返回 configured=true、ready、assistant_protocol=2、machine_protocol=1、四摘要匹配、model=deepseek-v4.1-flash、output_mode=tools。消费者原 `health()` 未检查 model/output_mode，本入口会检查。公共健康只验证服务/契约身份，不调用公共 enhanced retrieval 或旧助手18311。

根核后唯一 QA 在其已启动、独占的机器服务上串行执行（占位值须来自该次实际启动回执，不能照抄一个猜测端口）：

```powershell
& 'E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/rag-service/.venv/Scripts/python.exe' -B 'C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/i09-public-recall-assessment-01a1966c-v1/run_public_recall_assessment.py' --execute --runtime-url $qaOwnedRuntimeUrl --runtime-resource-file $qaPrivateRuntimeEnv
```

输入预算为一次公共 query、预期一次 Embedding、最多一次 DeepSeek assessment；不规划/改写重检索、不运行 draft/verification，不调用法宝/网页/OCR。公共非个人 PG 的 `BailianEmbeddings` 使用 cache_dir=None，不能借历史缓存宣称本次免费。若候选需超过一个完整批次，先存原始候选、窗口及批次数，0 模型结束，不截断后冒充完整核对。已有每阶段只请求一次的工具机制不变。

连接≤5秒、公共 query≤65秒、单模型≤90秒、其他单 HTTP≤15秒、入口总预算240秒并预留5秒收尾。QA 外层建议总上限300秒，包含启动≤30秒和 owned Job/端口清理≤20秒；不得仅依赖入口内部计时清理 QA 持有的进程。入口没有自有服务/端口/PG连接。实际 Embedding/token 费用不能从该公共响应得知；模型 usage 需 QA 保存机器侧实际回执，缺失写未知，不给虚构人民币硬上限。

入口保存公共原始请求/响应、真实 candidate ID/文本/摘要、原件字节摘要、前后正文检查、机器请求/SSE、原始阶段结果、现有 assessment coverage/安全诊断及结果 manifest。状态名是 `public_recall_assessment_recorded`，不将执行完成自动标成业务通过。

## 已证留源能力与边界

| 路径 | 已有本地修复与历史离线证据 |
|---|---|
| 首批成功、后批 `_parse` 坏 JSON/Schema/编号 | 保留此前已选原文，失败批不贡献来源，insufficient；有 batch_parse/类别/位置及计数 |
| 各批成功、联合解析失败 | 保留各批已选原文，selection_checked=false，不宣称联合充分；joint_parse 诊断 |
| 首次判断失败 | selected 为空，仍没有已支持来源；只能留下候选/窗口/失败类别，不能强造来源 |
| 上下文准备或图后处理失败 | 区分 context_preparation/graph_processing；后处理失败仍清空未完成检查的支持集，并非一律留源 |
| source_changed 或最终生命周期不通过 | 清空已选支持，不能保留为有效依据 |
| tools 在机器端或 SDKRuntime 严格传输层拒绝 | 常以 RuntimeErrorResponse → assessment_unavailable 返回；不会进入 `_parse` 并伪装成 batch_parse，需另存原始 rag_error/code |

上述图级留源分支此前通过合成/离线测试，本轮不重跑、不诱造付费失败。当前最小真实链最多一个 batch，不能自然覆盖“后批失败/联合失败”的已证离线路径，不应为制造失败增加付费调用。

原公共 invalid_assessment 同次原始模型输出不可得，新增修复未部署至18321，不能反推旧失败的实际 JSON、Schema、编号原因，也不能恢复旧已丢失来源。原请求继续标失败。

## 尚未覆盖

本地源码声明了 evidence-validation 模型/边界与能力标志，但定向检索未找到 `/api/v1/evidence/validate` 的路由注册；不能据此宣称远端实际404，也不能相信能力标志已实现该检查。当前 `PostgresEngine.current_evidence_with_counts` 主要核 ID/searchable/模型/文档状态与质量条件，未调用另有定义的内容摘要匹配函数。

本准备只用已有正文接口验证文档状态、开关和父片段字节。它不能证明片段级 searchable 仍为真，也不能取代完整 PG 生命周期谓词或时点之后的授权检查；原件 hash 相同也不代表现行效力。该限制须留在 QA 结论中，不通过新接口或改数据掩盖。

这次首段来源链不执行 plan、draft、verification，也不验证公共 `/retrievals` 最终图级 sources 序列化。后续完整四阶段须另核真实检索计划/事实槽位、实际召回与联合覆盖、逐字短引及全部句段支持、最终来源生命周期和页面原文定位。没有完成前，不标公共 RAG 或业务闭环通过。
