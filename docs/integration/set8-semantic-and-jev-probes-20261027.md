# 第八套提示修正与 Jev 长上下文诊断

日期：2026-10-27。集成代码 `728827c`（后续 `2bbb665` 仅补 run46 文档）。只复用 task `2026-0006` / run46 数据副本，没有新上传、OCR、人工批准或整套重跑。本记录不能代替网站新版本落表验收。

## 三规则真实 SDK 复测

证据目录：`C:/Users/28462/AppData/Local/Temp/hbcn-set8-semantic-20261027`。
`prompt_probe.py` 从 run46 的 40 项 finding 及数据库材料构造现有业务输入，只发送三项至既有 SDK/runtime，事务未提交。

- `SUPPORTING__GOODS_OR_SERVICE`: `pass`，认可中英文货物名称及明细粒度差异，结合规格、数量、单价和金额比较。
- `COMPLIANCE__SANCTION_SCREENING`: `needs_review`，真实名单核验缺口不等于不适用。
- `COMPLIANCE__REGULATION`: `needs_review`，真实法规核验缺口不等于不适用。

一次调用 60.032 秒；模型 `deepseek-v4.1-flash`，正常 `stop`，无技术错误。完整输入约 1,112,940 字符，SDK 记录输入 466,933、输出 1,119、推理 2,527 token、缓存读取 0；费用以服务账单为准。原始结果在 `prompt-probe-private.json`，调用唯一标记 `prompt-probe-once.json`。这是局部真实服务测试，未写入新业务审核 run 或页面。

## Jev 输入超长诊断

[TypeSafe 官方模型文档](https://docs.typesafe.ai/models.md) 当日说明默认每请求 64k / 每问题 32k token；实验请求头 `TypeSafe-Danger-Zone-Long-Context: true` 可提高至 262k，并明确长上下文更慢、准确度较低。公开接口能力不自动证明当前团队代理支持。

`jev_long_probe.py` 用 run46 材料和 findings 重建第一批完整 Jev 请求，保留三个问题及全部材料候选，单次发送上述请求头。请求 138,572 字符，1.499 秒返回 HTTP 400，安全分类 `input_too_large`，三项概率均为空。证据 `jev-long-context-summary.json`、私有原响应 `jev-long-context-private-response.json`、唯一调用标记 `jev-long-context-once.json`。

该请求是重建诊断，不能冒称与 run46 当时 138,528 字符的实际请求逐字相同。可以确认当前被测代理和配置没有因该请求头消除输入长度错误；尚不能区分代理未转发请求头、代理另有限制或上游实现差异。未把实验长上下文接入生产，也未更改 Jev 0.1/0.9 路由。失败仍由既有 SDK 接管。

模块离线定位发现 `_jev_state` 对相等的 `value` 与 `working_value` 重复序列化，是可以直接减少的冗余；正在独立模块分支实施最小去重，不删材料候选，不引入字段依赖白名单或新编码协议。实际缩减与后续整套结果须另记，不以本诊断宣布已解决 HTTP 400。
