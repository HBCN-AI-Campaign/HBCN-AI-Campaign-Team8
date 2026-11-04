# benchmark 剩余字段抽核与承诺语义修正

2026-11-04，仅本地 lfc；无上传、OCR、Qwen、数据库或站点操作。

## 抽核结论

将 benchmark 的 120 项字段参考与 checkpoint 工作值逐项对照，排除已经修复的利率、允许币种和支付指令歧义日期旧值；参考不是银行最终 gold。表格对象结构、规范化单位及只供视觉参考的项目不按字符串差异报错。重点核查结果如下。

|优先级|问题与原件证据|本轮处理|
|---|---|---|
|1|FOL commitment 已被写为“非承诺性循环授信”且状态 verified。原 PDF 第 11–12 页明确有借款人 Undertakings/Covenants；授信 uncommitted 性质不能替代借款人义务。|仅完善既有字段的标签、通用说明及 semantic_revision；旧语义结果失效，未新增字段或答案判断代码。1 次真实 SDK 与生产 resolver/apply 内存验证成功。|
|2|FOL interest_period 工作值主要列出各品种贷款期限与最长期间。第 37 页有 Interest Period 定义，第 40 页 §3.4 另外约定初始 tenor 或双方另行约定期间、适用附表/申请书，以及起止条件；当前值没有完整保留这一确定方式。|后续获得根会话明确授权，补既有字段通用说明及 revision；经现生产补源函数读取同 SHA 全 45 页，增加 1 次真实 SDK，生产 resolver/apply 内存验证通过。未把本例条号或固定答案写入提示。|
|3|FOL latest_date 为空；benchmark 参考采用当前函日期。第 5 页只有当前函与 existing letter 日期等原件事实，字段目录仅写“最新日期”，未给出修订/当前函等业务含义。|不足以判定空值一定错误；不将 benchmark 解释硬写成答案、不自动取全文最大日期。待明确字段含义。|

另外已看原件确认：报关申报日、进口日和打印日为不同角色，当前 date 取申报日；提单净重、毛重、包装件数分开，当前净数量未错取卷数；MT/kg、收款与付款账号的重点对照没有发现新的确定错值。计价单位是既有契约定义的数量分母单位，不能因 benchmark 展示 CNY/MT 而把当前 MT 当错值。支付指令 T/T、结算阶段选择不硬塞入汇款附言，不新增业务字段。

## 最小代码变化

`app/parsing/pipeline.py::field_resolution_definitions` 只修 FACILITY_LETTER.commitment：识别借款人的声明/义务，区分银行承诺性质，保留适用范围与原文覆盖缺口，不把文本来源核实当成履行/合规核实。使用现有定义指纹与 semantic_revision 让旧答案重新分析，同源成功结果仍可复用。

## 真实调用与落值边界

私有证据目录：`E:/HBCN_QA/parsing-benchmark-remaining-20261104-v1/`。

- 1 次 `run_business_analysis(field_resolution)`，模型 `deepseek-v4.1-flash`，137.994 秒。运行内部有 4 次模型交互、1 次 rag_search 工具执行及授权证据读取；不是“仅一次模型请求”。Token、工具事件及用量保留在 `sdk-result.private.json`；runtime 的 cost_usd=0 不是租户实际账单，实际费用未知。
- 实际输入是同 SHA 原 PDF 本次 pdfplumber 直接提取的第 **5、6、9、10、11、12、13、28、29、30、31、32、33、34、35 页**，不是全 45 页。没有传 benchmark 预期、参考摘要或人工转录。输入项格式为 `{page,text,method:pdf_native_text,source_sha256,bbox:null,block_id:null,field_keys:[commitment]}`。
- 模型返回 2038 字工作内容，涵盖有来源的借款人声明、承诺及持续义务，状态 `needs_review`，明确 uncommitted 仅是授信性质，并说明缺页完整性与履行未核实。证据引用页为 9、10、11、12、30、32、33（含重复引用），不编造定位坐标。
- 真实响应通过现有 `resolve_parse_fields` 技术 DTO 校验，再由原生产 `apply_document` 在内存写入工作值和规则投影。原 `_parsing` 未改变，其他工作值未变，新的定义/输入指纹可复用。没有写入站点数据库或宣称业务规则全部通过。
- 原缓存对 commitment 没有可信候选页，生产 `_native_source_pages` 原实现无法为它补原文。根会话已完成独立接缝修改：同 SHA 原件没有可信候选页时读取原生文本全页，不进行 OCR、不按旧模型答案选页；明确的候选页仍限定其范围。
- 补源后实际调用生产 `_native_source_pages`，本件 **45/45 页均取得原生文本，issues=[]**；原真实 SDK 的 15 页与新生产函数输出逐页 text 精确一致。将本笔真实原响应送入现有 `resolve_parse_fields`/`apply_document` 做禁止网络的离线回放，工作值与规则投影落值成功，其他工作值及 immutable receipt 保持原样。证据为 `full-native-replay-{input,result,applied,summary}.private.json`。该验证粒度是生产补源函数及目标字段 resolver/apply；没有伪造其他字段确认标记，不冒充整任务刷新。**15 页真实模型识别与 45 页来源消费回放分开成立，回放不能证明额外 30 页经过新模型识别；没有重复 API 调用。**

## 局部测试

`python -m unittest tests.test_parsing_commitment_reuse -v`：**1/1 通过**。合成 DTO 只验证旧语义答案失效、请求不带旧答案/旧解释、原件来源传递、内存落值及 immutable receipt 保留、同源重复调用复用。它不冒充真实识别准确性；真实响应证据另存上述目录。不重复上一轮利率、18 条旧测试或整套材料 OCR。

## 授权收尾：利息期确定方式

按字段目录已有“利息期”含义，本项缺口可明确区别于“贷款期限”字段，不需增加业务字段或扩入全部合同条款。只在 `field_resolution_definitions` 完善该字段标签、通用 note 及 `interest-period-not-loan-tenor-20261104` 修订标识：区分计息期间、贷款期限/最长展期与付息日；按原文保留初始期间、另行约定、附表/申请书及起止条件，不猜本笔日期。没有改 term、latest_date、共享 runtime 或业务判定。

私有证据：`E:/HBCN_QA/parsing-interest-period-badcase-20261104-v1/attempt2/`。

- 生产 `_native_source_pages` 验证原件路径及 SHA 后，因该字段没有可信候选页，实际读同件 **45/45 页原生文本，issues=[]**。未按旧模型证据页选范围。未输入 benchmark 或人工答案；字段源说明及其他来源均沿用现有生产结构。
- 只有 **1 次 SDK、1 次 DeepSeek 模型交互**，耗时 **26.396 秒**；输入 Token 20796、输出 995、reasoning 2705、缓存 read 1792（按服务原样记账，不自行推定各计费项包含关系）。无工具调用、新 OCR、Qwen、上传或数据库写入，实际账单未知。首次本地脚本因隔离 catalog 后缺少其他固定定义，在 SDK 调用前即停止；没有 call-start 或 API 请求，保留失败基线，修正本地对照脚本后仅实际请求一次。
- 新工作值 **680 字**，引用原件第 **37、40、28、30、32 页**，恢复确定机制、初始期限/另行约定、起算及付息日，并说明各品种最大 tenor 与实际已选期间的区别。SDK 返回 `verified` 为本字段文字机制识别状态，reminder 明确实际本笔起止未确定，不能推算，原生文字无 BBox，并保留原件日期冲突提示；不得据此说本笔期间或整项业务已经通过。
- 生产 `resolve_parse_fields` 与 `apply_document` 内存落值成功，其他工作值及 immutable `_parsing` 不变；新的同源定义/输入依据可复用。核查粒度为 **生产补源函数＋单个既有字段 resolver/apply**，隔离 catalog 仅用于限制收费输入为目标字段，不造其他字段已确认/保护标记，不冒充整个任务刷新、数据库或网页闭环。
- 独立语义复用测试扩为两个字段，`tests.test_parsing_commitment_reuse` **2/2 通过**，分别验证旧授信性质与旧贷款期限答案重新识别/内存落值并复用。根会话负责其他旧 fixture 集合断言及共享补源测试，本模块未再重跑那些文件。到此收尾，不继续扩大低价值差异排查。
