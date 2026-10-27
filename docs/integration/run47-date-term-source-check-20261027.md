# run47 日期与付款期限源规则核对

## 证据范围

本记录只读核对 run47（证据目录 `C:\Users\28462\AppData\Local\Temp\hbcn-set8-semantic-20261027`）与源规则，不修改状态、不调用模型。逐项证据来自 `c1-response.json` 的 `SUPPORTING__DATE_AND_TERM` finding 及其 `evidence_refs`。

## 源规则原文

`database/material/checklist_rules.json` 的 `SUPPORTING__DATE_AND_TERM` 包含：

- `seq=1`：`assert COMMERCIAL_CONTRACT.date <= min(COMMERCIAL_ORDER.date, WAYBILL.shipment_date, CUSTOMS_DECLARATION.date, PROFORMA_INVOICE.date, DRAWDOWN_INSTRUCTION.date, PAYMENT_INSTRUCTION.application_date)`。
- `seq=2`：`validate_date_logic_by_payment_terms(COMMERCIAL_CONTRACT.payment_terms)`，根据合同付款条款判断订单、装运、报关和发票日期逻辑。
- `seq=3`（`must_do=0`）：订单、运单、报关单属于可选文件。
- `seq=4`：`if payment_terms specify a window: assert DRAWDOWN_INSTRUCTION.drawdown_date within window from shipment/invoice; else (no term or negotiable): assert (DRAWDOWN_INSTRUCTION.drawdown_date - earliest_invoice_date) <= 3 months`。
- `seq=6`：`assert PAYMENT_INSTRUCTION.payment_date <= DRAWDOWN_INSTRUCTION.drawdown_date`。

同一条源逻辑和顺序见 `docs/integration/第八套规则到网站finding映射-20261026.json` 的 source rows 62–66。`seq=4` 的 3 个月上限只适用于没有明确期限或可协商的情形；有明确窗口时必须先执行窗口判断。

## run47 证据与结论

run47 的 `evidence_refs` 给出：商业合同 `2025-10-28`、形式发票 `2025-10-29`、运单装运日 `2025-10-29`、报关日 `2025-11-02`、付款日和提款日均为 `2026-10-12`，合同付款条款为 `O/A 90 days from B/L date`。这些年份和日期均由字段证据直接提供，未见将年份识别为 2026 的 OCR 迹象。

`O/A 90 days from B/L date` 是明确付款期限窗口，不属于“无期限/可协商”分支。以运单日 `2025-10-29` 为起点，90 天约至 `2026-01-27`；提款日 `2026-10-12` 超出该窗口。因而本项至少不能仅以“需确认 O/A 语义”结束：在业务确认该合同条款适用于本笔贸易后，seq=4 应给出不通过结论；若业务口径认为 O/A 仅是结算方式而非本规则付款期限，才需要记录该口径例外并保留人工提醒。

run47 当前 `needs_review` 暴露的是规则实现接缝：模型实际已经计算出约至 `2026-01-27` 的窗口截止日，但随后以材料中没有证明适用/排除该付款条款为由退回 `needs_review`。因此问题不是没有计算 90 天，而是把没有证据支持的潜在例外当成了阻断理由。该结论不改变本轮结果，也不把 benchmark 当作金标。
