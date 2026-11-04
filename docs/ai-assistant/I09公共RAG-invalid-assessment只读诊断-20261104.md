# I09 公共 RAG invalid_assessment 只读诊断（2026-11-04）

结论：本次公共来源链未通过；**零来源在 RAG 原始回执中已出现，不是主站 helper 丢源。** 本轮只读 QA 现有文件、本地源码与 Git 历史对象，不改 QA 目录或产品，不运行测试，无 HTTP/模型/检索/Embedding/OCR/SQL/SSH/服务动作，不发第二次请求。

## 实际回执已证明

QA `qa-01a1a0f4/public-rag-source-once-20261104-v1`：北京时间 04:38:37.908–04:38:52.432，唯一 `POST http://127.0.0.1:18321/api/v1/retrievals`，`business_rules/top_k=3/knowledge_base/reference`。HTTP 200，服务 0.5.3/契约 1.3.3；raw.sources=0、helper.evidence=0、`insufficient/invalid_assessment`、1 轮，`knowledge_base=ok`、`rerank_status=disabled`。`input_complete/selection_checked=false`、source_documents 为空、missing 为空。原始 HTTP 正文 SHA 为 `ce2be388d90d6603363d3c9664bf96bcf6559533c67245cb5ac5a108c00322aa`。

`knowledge_base=ok` 只表明分支报告成功，不能证明命中数量、目标 document 已被召回或质量过滤情况；原回执没有候选计数/ID、assessment 输出、异常类型、阶段或 provider 用量。两个 field 槽位造成多值提示，但实际已检索且不是 clarification stop，不能据此认定它导致判断格式异常。

## 本地及历史实现如何产生该结果

10-29 部署记录指向 RAG 固定提交 `d73acf32d36457b3a39e4707b4394f1abdf00180`。只读该 Git 对象确认 answer_graph/evidence_assessment/runtime_client 与当前本地文件去除 CRLF 差异后相同；**不证明现服仍为该提交**，0.5.3/1.3.3 也不是源码身份证明。

- `evidence_assessment.py:53` 用 `json_object` + 严格 `Assessment`：单一 JSON 对象（或单一完整 fence），relevant/sufficient 必须是布尔，selected 为本批 1-based 整数编号，禁止额外字段；非 JSON、字段类型/长度/编号越界都会失败。
- `answer_graph.py:355` 的宽异常分支将 **整个 assess try** 内的 ValueError/TypeError/ValidationError 归为 `invalid_assessment`。除了上述解析，后续适用性/选集处理中的同类异常也可能进入这里。因此不能仅凭 stop 认定“模型输出了散文”或精确到某一行。
- 该分支不删除 state.evidence 候选，但覆盖 `supported_evidence=[]`，并重置覆盖信息；没有保存失败前批次的选集。`generate_answer=False` 的最终组装只取 supported_evidence，故内部候选即使存在，也会得到 sources=[]。这解释一种可复现的已知丢失路径，**不是本次候选确实存在的证明**；空候选也会被 pack_batches 包为一个空批并调用 assessment。
- legacy runtime 从 `/runs` 的 assistant_result.answer 取普通文本，随后由上面解析器检查；structured 模式已有 `/rag/runs`、stage/schema 摘要、严格 rag_result 检查。structured 传输/Schema 错误通常转换为 RuntimeErrorResponse → assessment_unavailable，而合法 Schema 但 selected 越界仍可触发 invalid_assessment。现服 mode/model/上游终态本轮均未知。

10-23 历史记录曾真实取得 20 个候选，核对返回 2441 字符业务说明、JSONDecodeError、同 stop/零来源；这是相似先例，不能当本次 assessment 原文。对应本地测试也明确断言 prose/越界编号被拒绝且 sources=[]。本轮仅读测试源码，未运行或计为新通过。

## 可复用实现与最小方向（未实施）

1. 已有 `assess_context.incomplete` 可保留此前成功批次的 selected/coverage；目前只包住 RuntimeErrorResponse，不包 `_parse` 的格式失败。最小方向是在批次/联合解析处局部捕获，保留**已成功核对**的选集与失败阶段，继续标 insufficient，不把格式错误判断当规则事实；复用现有最终生命周期核对。不能直接把所有候选提升成“已支持来源”。
2. `test_retrieval_partial_failure.py` 与 `test_evidence_context.py:127` 已有独立检索分支失败仍留成功来源、后续 runtime 失败保留前批选集的机制；草稿/支持复核失败也已有留源提示。可沿这些现有分支补齐解析失败，不新建 Agent、门限或人工前置。纯检索 `/query` 已有独立候选路径，不能将它未执行的结果挪作本次增强检索通过，也不擅自切入口再试。
3. 先查实际运行 mode/版本和这次判断原文，再决定是否接既有版本化机器契约。代码已有结构化适配不等于常驻部署/当前授权模型已验收；不照搬历史 Qwen 配置、不新增默认模型、不靠 JSON 截取修复、扩大阈值、质量放行或重试掩盖问题。文档中旧 `mode=text` 与代码实际 `legacy|structured` 不一致，后续必须按实际部署版核对。

## 根后续若授权同 query 只读日志，最少需取

仅上述时间窗口对应请求的部署提交/代码摘要、运行模式与已配置模型 ID（无密钥/DSN）；检索原命中/质量过滤/返回/归并数量及本问题候选 ID；assessment 批次与窗口数、原始返回摘要及受控原文、准确异常类别/字段位置/阶段、首次失败前成功选集数；已有 request/run 关联标识及实际用量。现回执没有关联 ID，不能猜日志入口或扫描其他请求。只有原始 assessment 和精确失败点，才能区分非 JSON、Schema/编号异常或其他本地处理错误。零返回不能证明质量门禁全挡、资料缺失、权限不足或资源不存在。

证据摘要另存独立 `pkulaw-i09-public-rag-assessment-diagnostic-01a1966c-v1/readonly-diagnostic.json`；不写 QA 目录、不改原两 GET 证据。完成后待根反馈。
