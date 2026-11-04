# benchmark 剩余字段抽核与承诺语义修正

2026-11-04，仅本地 lfc；无上传、OCR、Qwen、数据库或站点操作。

## 抽核结论

将 benchmark 的 120 项字段参考与 checkpoint 工作值逐项对照，排除已经修复的利率、允许币种和支付指令歧义日期旧值；参考不是银行最终 gold。表格对象结构、规范化单位及只供视觉参考的项目不按字符串差异报错。重点核查结果如下。

|优先级|问题与原件证据|本轮处理|
|---|---|---|
|1|FOL commitment 已被写为“非承诺性循环授信”且状态 verified。原 PDF 第 11–12 页明确有借款人 Undertakings/Covenants；授信 uncommitted 性质不能替代借款人义务。|仅完善既有字段的标签、通用说明及 semantic_revision；旧语义结果失效，未新增字段或答案判断代码。1 次真实 SDK 与生产 resolver/apply 内存验证成功。|
|2|FOL interest_period 工作值主要列出各品种贷款期限与最长期间。第 40 页 §3.4 另外约定初始 tenor 或双方另行约定期间、适用附表/申请书，以及起止条件；当前值没有完整保留这一确定方式。|记录为待优化的语义覆盖项。本轮不追加修改或调用，不能说现值完全无来源。|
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
