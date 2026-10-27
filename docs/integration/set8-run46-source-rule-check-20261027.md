# 第八套 run46 源规则核对

## 范围

本记录只核对两条规则的源定义与 run46 结果，不修改数据库、规则状态或模型输出。证据目录：`C:\Users\28462\AppData\Local\Temp\hbcn-set8-window-20261027`；本轮审核为 `run_id=46`。

## DRAWDOWN__DRAWDOWN_DATE

源文件 `database/material/checklist_rules.json` 明确包含三条子规则：提款日非空、提款日不是中国/币种对应假日、以及 `DRAWDOWN_INSTRUCTION.drawdown_date >= today`。映射文件 `docs/integration/第八套规则到网站finding映射-20261026.json` 同样记录“提款日应当不早于当前日期”，逻辑为 `drawdown_date >= today`。

因此，运行日为 2026-10-27 时，材料提款日 2026-10-12 触发该子规则失败。run46 对该项判为 `fail` 是源规则的直接结果，不能为了贴合 benchmark 删除或降级这一结论。需要另行确认的是，产品是否允许把运行日作为可配置的业务基准日；这属于规则参数设计，不是本次 benchmark 调整。

## DRAWDOWN_VS_FACILITY_LETTER__INTEREST_RATE

源规则同样包含三条子规则：提款指令利率非空；在 `must_do=0` 的情况下与 FOL 利率比对；以及当 FOL 利率为“agreed by lender”模式时跳过精确比对。映射原表明确写有：`if FACILITY_LETTER.interest_rate is 'agreed by lender' pattern: skip`。

本套材料中 FOL 利率条款为“to be agreed by the Lender and the Borrower before the Utilization Date”，属于该例外模式；提款指令存在利率文本。因此 run46 判为 `pass` 与源规则一致，不能人为增加 `needs_review` 门槛。人工提醒仍可保留为业务提示，但不改变规则状态。

## 结论

- 提款日规则：`fail` 有源规则依据，benchmark 的 `pass` 不是金标。
- 利率规则：`pass` 有源规则例外依据，benchmark 的 `fail` 不应覆盖它。
- 两项差异均应记录为“源规则与 benchmark 口径差异”，而不是强行修正 run46。

## 三项回归关注点

以下结论仅用于下一轮回归核对，不直接删除规则或改写状态：

- `DRAWDOWN_VS_FACILITY_LETTER__INTEREST_PERIOD`：提款指令原文为 1 个月，FOL 第 28 页列明 1/3/6 个月并允许 lender agreed period。现有原文足以完成列表判断；当前待复核主要来自字段标签未映射，不应把该缺口当成业务证据缺失。
- `DRAWDOWN_VS_FACILITY_LETTER__MATURITY_DATE`：提款日 2026-10-12、到期日 2026-11-11，FOL 条款支持 1/3/6 个月。源规则仍要求假日核验，当前材料本身不能替代假日服务结果，因此保留该缺口，不预先翻绿。
- `DRAWDOWN_VS_FACILITY_LETTER__TENOR`：映射中属于 `quality_or_website_extra`，没有 checklist 源子规则对应。本轮保留该业务 finding，不删除、不改变 39 条规则分母；后续只核对它是否重复传播 facility 未唯一关联，不将其作为额外 gate。
