# 第八套 run47：提示修正、等值字段去重与真实页面回归

2026-10-27，本地 `lfc@a1055324a760cccef3daa89fa788ba221658f8e9` 固定版本。集成提示修正 `7af80da` 与 Jev 等值工作值去重 `a105532`；后端定向测试 40/40 通过。只复用 task `2026-0006`、7 件 54 页原件及既有解析缓存，没有新上传、OCR 或人工批准。

## 本轮真实执行

证据目录 `C:/Users/28462/AppData/Local/Temp/hbcn-set8-semantic-20261027`。唯一 POST 标记 `post-once.json`，开始 11:32:01，892.344 秒返回 HTTP 200；新 run47，数据库时间 `2026-10-27 03:46:53.538521`（UTC）。

- 40 findings：14 pass / 3 fail / 3 not_applicable / 20 needs_review。
- 39 业务项全部进入 C1、全部返回结构化结果；另 1 项为解析质量提示。
- 13 批 SDK 各 3 项，全部正常 stop，无压缩或技术输出失败。业务层已判断 20 / 未决 19，未决是模型给出的业务状态，不是缺少结构化结果。
- Jev 13 批仍 HTTP 400，安全分类 `input_too_large`，均由既有 SDK LLM 接管；不声称 Jev 已解决。
- 首批实际 Jev 请求由 run46 的 138,528 降至 115,668 字符（约 16.5%）。候选、规则、SDK 输入和 0.1/0.9 路由未因该去重改变。
- 报告 GET 与持久化 GET 均 200，持久化 run_id=47，findings 与 POST 完全一致。

`summary.json` 的 `documents_unchanged=false` 需准确解释：只发生 doc36 的 `_parsing_current.field_resolution` 三个执行元数据列表变化（attempted_ids / applied_ids / applied_fields）；所有业务字段值与其他六件文档未变化。没有本轮字段模型调用。详见 `document-diff-summary.json` 和 `parsing-metadata-diff.json`，不能把整行不同说成业务值被改写。

## 相对 run46 与 benchmark

38 行 benchmark 完整覆盖，23/38 状态一致（run46 为 19/38）；另 2 个网站项无 benchmark 行。不能把该比率当准确率或把 benchmark 全部当真值。

相对 run46，币种、利息期、资金流向由 needs_review 改为 pass；两项外部合规由 not_applicable 改为 needs_review；支付方式由 needs_review 改为 fail。利息期已消费 FOL 的 1/3/6 月条款与提款 1 个月原文。金额与日期硬差异继续保留。

货物名称的语种、规格详略不再被当成矛盾；但 goods 整项仍 needs_review，理由为来源规则同时包含外部禁限领域、手册和用途子检查。正在核查其与独立 E57/E60 finding 的源表范围，不能以局部 goods probe 的 pass 覆盖全组，也不能擅自删除必做检查来对齐 benchmark。支付方式 O/A 的源规则含义、日期/付款期限与额外 TENOR 的范围仍需逐源核查。

## 实际浏览器验收

复用项目 Playwright 与已安装 Edge，无下载浏览器。真实登录 reviewer、进入任务页，等待页面显示本轮 14/3/3/20；展开 E57，点击原文定位，PDF 第 2 页真实用途 BBox 红框；打开最终回复中的含未决报告预览并下载 HTML。报告显示 run47，数据与页面一致。PDF 200/206、报告预览/下载 200，pageerrors=[]；`browser-checks.json` 全部检查通过。实际查看 `browser-source.png`、`browser-report.png`，没有执行最终批准。

## 调用与限制

本轮 13 次 SDK，模型 deepseek-v4.1-flash；SDK 记录 input 2,542,008 / output 16,754 / reasoning 49,553 / cache_read 1,638,784 / cache_write 0。按忙时公开价且 input 不含 cache_read、reasoning 已含输出费用的假设约 ¥5.55；若 reasoning 另计输出则约 ¥5.94。SDK 与租户账单语义未核实，实际费用未知；cost_usd=0 不能解释为免费。Jev 13 个失败请求的实际计费未知。

另作一次不写库的 Jev 诊断：按[官方 state 文档](https://docs.typesafe.ai/concepts/state.md)将同一重建 state 从 JSON 字符串改为原生对象，默认上下文、三个原问题不变；请求 104,861 字符，1.627 秒，仍 400 input_too_large、无概率。只证明当前被测代理中原生对象格式也未解决超长；未接入生产。证据 `jev-object-state-summary.json` 与唯一标记 `jev-object-state-once.json`。

整套技术输出、持久化、原文查看与含未决报告本轮通过；逐规则业务质量及 Jev 大输入问题仍在修复，未宣称 benchmark 全部达标或终审通过。不合 main、不推送部署。
