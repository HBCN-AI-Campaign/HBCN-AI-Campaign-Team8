# benchmark 剩余字段抽核与承诺语义修正

2026-11-04，仅本地 lfc；无上传、OCR、Qwen、数据库或站点操作。

## 抽核结论

将 benchmark 的 120 项字段参考与 checkpoint 工作值逐项对照，排除已经修复的利率、允许币种和支付指令歧义日期旧值；参考不是银行最终 gold。表格对象结构、规范化单位及只供视觉参考的项目不按字符串差异报错。重点核查结果如下。

|优先级|问题与原件证据|本轮处理|
|---|---|---|
|1|FOL commitment 已被写为“非承诺性循环授信”且状态 verified。原 PDF 第 11–12 页明确有借款人 Undertakings/Covenants；授信 uncommitted 性质不能替代借款人义务。|仅完善既有字段的标签、通用说明及 semantic_revision；旧语义结果失效，未新增字段或答案判断代码。1 次真实 SDK 与生产 resolver/apply 内存验证成功。|
|2|FOL interest_period 工作值主要列出各品种贷款期限与最长期间。第 37 页有 Interest Period 定义，第 40 页 §3.4 另有一般确定机制、终止例外及跨页至第 41 页的另约付息安排。|第一次真实 SDK 改善一般确定机制，但遗漏终止例外及跨页付息安排，不能称起止条件完整；获准仅补通用例外/续文提示并额外调用一次，结果见文末。未把本例条号或固定答案写入提示。|
|3|FOL latest_date 为空；benchmark 参考采用当前函日期。第 5 页只有当前函与 existing letter 日期等原件事实，字段目录仅写“最新日期”，未给出修订/当前函等业务含义。|不足以判定空值一定错误；不将 benchmark 解释硬写成答案、不自动取全文最大日期。待明确字段含义。|

另外已看原件确认：报关申报日、进口日和打印日为不同角色，当前 date 取申报日；提单净重、毛重、包装件数分开，当前净数量未错取卷数；MT/kg、收款与付款账号的重点对照没有发现新的确定错值。计价单位是既有契约定义的数量分母单位，不能因 benchmark 展示 CNY/MT 而把当前 MT 当错值。支付指令 T/T、结算阶段选择不硬塞入汇款附言，不新增业务字段。

## 最小代码变化

`app/parsing/pipeline.py::field_resolution_definitions` 只完善 FACILITY_LETTER 的既有 commitment、interest_period 字段说明。前者识别借款人的声明/义务、区分银行承诺性质；后者区分利息期与贷款期限，并要求读取相邻子项、实质例外和跨页续文。保留原文覆盖缺口，不把文本来源核实当成履行/合规核实。使用现有定义指纹与 semantic_revision 让旧答案重新分析，同源成功结果仍可复用。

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
- 新工作值 **680 字**，引用原件第 **37、40、28、30、32 页**，改善一般确定机制、初始期限/另行约定、起算及付息日，并说明各品种最大 tenor 与实际已选期间的区别。**根会话逐字复核发现 §3.4(b) 当期终止例外及 §3.4(c) 跨页另约付息安排遗漏，因此不能称起止条件完整。**SDK 返回 `verified` 仅为该笔模型识别状态，不能抵销实际摘要遗漏；实际本笔起止未确定，不能推算。原生文字无 BBox，原件日期冲突提示仍保留；不得据此说本笔期间或整项业务已经通过。
- 生产 `resolve_parse_fields` 与 `apply_document` 内存落值成功，其他工作值及 immutable `_parsing` 不变；新的同源定义/输入依据可复用。核查粒度为 **生产补源函数＋单个既有字段 resolver/apply**，隔离 catalog 仅用于限制收费输入为目标字段，不造其他字段已确认/保护标记，不冒充整个任务刷新、数据库或网页闭环。
- 独立语义复用测试扩为两个字段，`tests.test_parsing_commitment_reuse` **2/2 通过**，分别验证旧授信性质与旧贷款期限答案重新识别/内存落值并复用。根会话负责其他旧 fixture 集合断言及共享补源测试，本模块未再重跑那些文件。到此收尾，不继续扩大低价值差异排查。

## 定向补漏：相邻例外与跨页付息安排

根会话核对 attempt2 输入与实际输出后，明确授权仅补 interest_period 的通用相邻子项/例外/续文要求，再增加一次真实 SDK。note 新增“一并读取相邻编号子项、覆盖一般规则的例外与跨页续文，保留对起止及付息安排有实质影响的条件；来源已有而摘要未覆盖的内容不能称为完整”，semantic_revision 升为 `interest-period-adjacent-exceptions-20261104-v2`。没有加入本例条号、具体触发条件或参考答案，没有新增字段或代码答案。

私有证据：`E:/HBCN_QA/parsing-interest-period-badcase-20261104-v1/attempt3/`；复用现有脚本另存 `execute_interest_period_attempt3.py`，保持 attempt2 原始证据。

- 仍经生产补源函数核对同 SHA 原件，取得 **45/45 页原生文字，issues=[]**。新请求仅目标既有字段；断言不含 checkpoint 旧答案及 attempt2 的 680 字答案，不传人工条款摘要或 benchmark 参考。
- 本次 **1 次额外 SDK、1 次模型交互**，DeepSeek 耗时 **49.393 秒**，输入 Token **20841**、输出 **1187**、reasoning **6455**、缓存 read **1792**、write **0**；无工具调用。服务 cost_usd=0 不作为账单，实际费用未知。**interest_period 合计为 2 笔收费实调（attempt2 与 attempt3），前一笔确已成功调用，不能改记为未调用或失败。**未新增 OCR、Qwen、上传或数据库操作，没有连续重试。
- 新工作值 **629 字**，已保留全额偿还、提前还款、其他清偿或银行宣布立即全额到期时当期结束的主要例外，以及双方可在相关附表另约付息安排。人工对照原文第 40–41 页确认这两项不再整段遗漏；原文的 `is or is due to be` 在中文工作值中被概括为“被全额偿还”等，未逐字体现“应予偿还”，因此本次不声称全文每个条件均无损复述或所有起止条件完整。具体本笔期间和日期仍未确定。
- resolver 的 `errors=[]`；生产 apply 内存落值成功，immutable `_parsing` 及其他工作值不变，新定义/来源依据可复用。SDK 字段状态仍为 `verified`，**不能等同全部证据定位已通过**：模型为原页仅显示 `(b)`、`(c)` 的两条引文增加 `3.4 ` 前缀，现有逐页来源校验将两条标为 `unverified`，移除可定位 page，保留 reported_page=40 供审计；第 41 页续文引用已核实，全部 BBox 仍为空。该限制据实保留，不改校验器、不伪造定位、不另调模型。
- 本轮只执行约定的真实单字段源→SDK→resolver/apply 内存核对及差异检查；不扩新测试、整任务刷新、网页或数据库验收。最终结论是**一般机制及两类漏项已改善，部分引文未核实和摘要细粒度缺口仍存在**，不宣称完整闭环通过。
