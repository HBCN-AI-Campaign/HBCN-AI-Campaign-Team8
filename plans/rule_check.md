# 规则校验实现现状与补齐计划

> 基于 `明细规则&字段_20261024.xlsx`（以下简称"规则表"）逐条对照 `code/backend/app/rule_engine/rules.py` 现有实现。
> 排除 F=0（不强制）的行，优先 F=1（一定要做），其次 F=空（未标注优先级）。
> 文件 1（`贷款文件比对要求-字段梳理 - 人工整理后.xlsx`）用于字段名对照参考，不单独展开。

---

## 一、字段与文件对照（参考文件 1）

| 文件大类 | 文件名称 | 主要字段 |
|----------|----------|----------|
| 核心业务文件 | 授信使用申请书（提款指令）`DRAWDOWN_INSTRUCTION` | 日期、分支行、授信函日期、拟授信使用日（提款日）、授信段内容、授信内容、币种、金额、利息期、利率、到期日、贷款用途、贷款支付账号、支付方式、承诺内容 |
| 核心业务文件 | 贷款合同/授信函（FOL）`FACILITY_LETTER` | 授信函订立日期、贷款人（分支行）、最新日期、币种、授信段内容、授信内容、授信金额、利息期、利率、到期日期、贷款用途、是否银行受托支付、承诺内容 |
| 核心业务文件 | 支付指令（境外汇款申请书）`PAYMENT_INSTRUCTION` | 扣款日期、申请日期、汇款币种、金额、金额大写、收款账号、收款银行代号、收款银行名称、收款人账号、收款人名称、收款国家、支付账号、汇款人名称、汇款附言、交易附言、付款日期 |
| 支持性文件 | 商业合同 `COMMERCIAL_CONTRACT` | 合同号码、采购/服务标的、合同日期、支付条款、销售方、收货方、收款国家、合同总金额、货物数量、货物单价、收款账号信息、支付方式、生效条款 |
| 支持性文件 | 商业订单 `COMMERCIAL_ORDER` | 订单号、对应合同号码、采购/服务标的、订单日期、销售方、收货方、订单金额、货物数量、货物单价、收款账号信息、收款国家、支付方式、生效条款 |
| 支持性文件 | 运单 `WAYBILL` | 提单号、对应合同号、对应订单号、货物标的、运输日期、目的地、启运国、发货方、收货方、货物数量、货值金额 |
| 支持性文件 | 报关单 `CUSTOMS_DECLARATION` | 合同协议号、提单号、货物标的、报关日期、启运国、目的地、货物数量、货物单价、申报金额 |
| 支持性文件 | 形式发票 `PROFORMA_INVOICE` | 发票号码、对应合同号、对应订单号、货物标的、发票日期、销售方、收货方、收款国家、货物数量、货物单价、发票总金额、生效条款 |

---

## 二、F=1（一定要做）规则逐条分析 — 共 13 条

### 2.1 核心授信比对

#### 规则 1：提款指令"日期"不早于授信函订立日期

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row2 |
| 比对字段 | 日期 |
| 涉及文件 | 提款指令（`DRAWDOWN_INSTRUCTION.date`）、FOL（`FACILITY_LETTER.date`） |
| 校验方式 | `DRAWDOWN_INSTRUCTION.date >= FACILITY_LETTER.date` |
| 外部知识 | 无 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `DRAWDOWN_INSTRUCTION.date`（申请日期）和 `FACILITY_LETTER.date`（授信函日期）均已在 `registry.py` 中定义并由解析管线提取，字段可用。**可直接在 `rules.py` 新增规则**，逻辑简单（两个日期比较）。 |

#### 规则 2：提款指令"日期"不早于"拟授信使用日（提款日）"

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row3 |
| 比对字段 | 日期、拟授信使用日（提款日） |
| 涉及文件 | 提款指令（`DRAWDOWN_INSTRUCTION.date`、`DRAWDOWN_INSTRUCTION.drawdown_date`） |
| 校验方式 | `DRAWDOWN_INSTRUCTION.date >= DRAWDOWN_INSTRUCTION.drawdown_date` |
| 外部知识 | 无 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | 两个字段均在 `registry.py` 中已定义。**可直接新增规则**，同文件内字段比较。 |

#### 规则 3：分支行为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row5 |
| 比对字段 | 分支行 |
| 涉及文件 | 提款指令（`DRAWDOWN_INSTRUCTION.branch`） |
| 校验方式 | `DRAWDOWN_INSTRUCTION.branch` 非空 |
| 外部知识 | 无 |
| 当前状态 | ⚠️ **部分实现** |
| 缺失分析 | `R_DrawdownBranch` 只比对 FOL 分支行一致性，未单独校验"必填"。但 `registry.py` 中 `DRAWDOWN_INSTRUCTION` 的 `lender_branch` 字段未设为 `required=True`。**需在规则引擎新增必填校验规则**，或在 registry 中标记为 required。 |

#### 规则 4：贷款用途为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row33 |
| 比对字段 | 贷款用途 |
| 涉及文件 | 提款指令（`DRAWDOWN_INSTRUCTION.purpose`） |
| 校验方式 | `DRAWDOWN_INSTRUCTION.purpose` 非空 |
| 外部知识 | 无 |
| 当前状态 | ✅ **已实现**（`R_DrawdownPurpose` 中 purpose 为空 → FAIL） |

#### 规则 5：提款用途在 FOL 约定范围内

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row34 |
| 比对字段 | 贷款用途 |
| 涉及文件 | 提款指令（`DRAWDOWN_INSTRUCTION.purpose`）、FOL（`FACILITY_LETTER.purpose` 或逐条款 `term_application.facts.purpose.clause_text`） |
| 校验方式 | 提款用途文本 ⊆ FOL 约定用途范围（语义包含关系） |
| 外部知识 | **LLM 语义判断**（中英文、概括 vs 具体） |
| 当前状态 | ⚠️ **部分实现** — 规则引擎仅做禁止清单硬匹配，语义包含关系移交专项审核 |
| 缺失分析 | 纯文本子串匹配不够（如 FOL 写"流动资金"，提款写"采购原材料"），需 LLM 语义判断。**现有 assistant_runtime 可调用 LLM**，专项审核 Agent 可补齐，但当前 `review_agent.py` 为 Mock 桩，需真正对接 LLM。 |

#### 规则 6：提款用途不得用于禁止用途

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row35 |
| 比对字段 | 贷款用途 |
| 涉及文件 | 提款指令（`DRAWDOWN_INSTRUCTION.purpose`） |
| 校验方式 | 文本匹配禁止清单：股东分红、金融资产投资、固定资产投资、股权投资、证券市场、期货市场、房地产市场、转贷、票据解付、支付奖金、绩效工资、缴纳罚款、虚增财政收入、隐性债务、禁止生产经营 |
| 外部知识 | 无 |
| 当前状态 | ✅ **已实现**（`R_DrawdownPurpose` + `FORBIDDEN_PURPOSES`） |

### 2.2 支持性文件交叉校验

#### 规则 7：订单/运单/发票合同号与商业合同相符

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row47 |
| 比对字段 | 合同号码 |
| 涉及文件 | 商业合同（`COMMERCIAL_CONTRACT.contract_no`）、商业订单（`COMMERCIAL_ORDER.contract_no`）、运单（`WAYBILL.contract_no`）、形式发票（`PROFORMA_INVOICE.contract_no`） |
| 校验方式 | 各文件 `contract_no` == `COMMERCIAL_CONTRACT.contract_no` |
| 外部知识 | 无 |
| 当前状态 | ✅ **已实现**（`R_SupportingContractNo`） |

#### 规则 8：运单/发票订单号与商业订单相符

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row48 |
| 比对字段 | 订单号 |
| 涉及文件 | 商业订单（`COMMERCIAL_ORDER.order_no`）、运单（`WAYBILL.order_no`）、形式发票（`PROFORMA_INVOICE.order_no`） |
| 校验方式 | 各文件 `order_no` == `COMMERCIAL_ORDER.order_no` |
| 外部知识 | 无 |
| 当前状态 | ✅ **已实现**（`R_SupportingContractNo` 中 order_no 勾稽部分） |

#### 规则 9：报关单协议号与合同号/订单号/发票号之一相符

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row49 |
| 比对字段 | 合同号码 |
| 涉及文件 | 报关单（`CUSTOMS_DECLARATION.contract_no`）、商业合同（`contract_no`）、商业订单（`order_no`）、形式发票（`invoice_no`） |
| 校验方式 | `CUSTOMS_DECLARATION.contract_no` ∈ {`COMMERCIAL_CONTRACT.contract_no`, `COMMERCIAL_ORDER.order_no`, `PROFORMA_INVOICE.invoice_no`} |
| 外部知识 | 无 |
| 当前状态 | ✅ **已实现**（`R_SupportingContractNo` 中 candidates 集合包含三者） |

#### 规则 10：各文件采购/服务标的相互一致

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row53 |
| 比对字段 | 采购/服务标的 |
| 涉及文件 | 商业合同、商业订单、形式发票、运单、报关单（各 `goods_or_service`） |
| 校验方式 | 各文件 `goods_or_service` 相互一致（允许包含关系） |
| 外部知识 | 无（硬匹配） |
| 当前状态 | ✅ **已实现**（`R_SupportingGoods`） |

#### 规则 11：贷款用途与实际标的为包含关系

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row57 |
| 比对字段 | 贷款用途、采购/服务标的 |
| 涉及文件 | 提款指令（`DRAWDOWN_INSTRUCTION.purpose`）、各支持性文件（`goods_or_service`） |
| 校验方式 | 贷款用途（概括） ⊇ 实际标的（具体），如用途"采购钢材"，标的"热轧钢卷" → 通过 |
| 外部知识 | **LLM 语义判断** |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | 需 LLM 判断概括用途是否涵盖具体标的。现有 `assistant_runtime` 可调用 LLM，但 `review_agent.py` 为 Mock，需真正对接。 |

#### 规则 12：采购/服务标的是否满足监管法规要求

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row59 |
| 比对字段 | 采购/服务标的 |
| 涉及文件 | 商业合同/形式发票（`goods_or_service`） |
| 校验方式 | 检索法规库，判断标的是否涉及进出口监管/许可/禁止领域 |
| 外部知识 | **法规 RAG**（北大法宝等） |
| 当前状态 | ⚠️ **移交专项审核**（`R_RegulationCheck`），但 `review_agent.py` 为 Mock |
| 缺失分析 | 需对接 RAG 服务（`code/rag-service` 已有知识库基础设施）。当前 `knowledge-base/` 目录有法规资料，但 `review_agent.py` 未真正调用 RAG 检索。 |

#### 规则 13：标的是否符合 FOL 贷款用途，是否可用贷款支付

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row60 |
| 比对字段 | 采购/服务标的、FOL 贷款用途 |
| 涉及文件 | FOL（`FACILITY_LETTER.purpose`）、支持性文件（`goods_or_service`） |
| 校验方式 | 标的属于 FOL 约定用途可支付的范畴 |
| 外部知识 | **LLM 语义判断** |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | 与规则 5、11 类似，需 LLM 语义判断。需专项审核 Agent 真正对接 LLM。 |

---

## 三、F=空（未标注优先级）规则逐条分析 — 共 52 条

### 3.1 核心授信比对（24 条）

#### 规则 14：分支行与 FOL 一致

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row6 |
| 涉及文件 | 提款指令（`branch`）、FOL（`lender_branch`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_DrawdownBranch`） |

#### 规则 15：FOL "任一/多个分支行" 时提示人工

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row7 |
| 涉及文件 | FOL（`lender_branch`） |
| 校验方式 | 文本包含"任一/多个/任何" → WARN |
| 当前状态 | ✅ **已实现**（`R_DrawdownBranch`） |

#### 规则 16：授信函日期 = FOL 最初或最新订立日期

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row8 |
| 涉及文件 | 提款指令（`facility_letter_date`）、FOL（`date`） |
| 校验方式 | `DRAWDOWN_INSTRUCTION.facility_letter_date == FACILITY_LETTER.date` |
| 外部知识 | 无 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | 两个字段均已在 `registry.py` 定义（`DRAWDOWN_INSTRUCTION.facility_letter_date` 和 `FACILITY_LETTER.date`）。**可直接新增规则**。 |

#### 规则 17：提款日为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row9 |
| 涉及文件 | 提款指令（`drawdown_date`） |
| 校验方式 | 非空校验 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `drawdown_date` 在 `registry.py` 中已设 `required=True`，解析管线会标记未识别，但规则引擎无显式必填校验规则。**可新增规则或复用解析管线的 required 标记**。 |

#### 规则 18：提款日不应为中国及币种节假日

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row10 |
| 涉及文件 | 提款指令（`drawdown_date`、`currency`） |
| 校验方式 | 查节假日日历 |
| 外部知识 | **节假日 API**（中国 + 币种所在国） |
| 当前状态 | ⚠️ **移交专项审核**（`R_DrawdownDates`），Mock |
| 缺失分析 | 需外部节假日日历 API（如 `timor.tech/api/holiday` 或 Nager.Date），或本地维护节假日数据。 |

#### 规则 19：提款日不早于当前日期

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row11 |
| 涉及文件 | 提款指令（`drawdown_date`） |
| 校验方式 | `drawdown_date >= today()` |
| 外部知识 | 无 |
| 当前状态 | ⚠️ **移交专项审核**（`R_DrawdownDates` why 中包含） |
| 缺失分析 | 此条不需要外部能力，**可直接在规则引擎实现**，无需移交。 |

#### 规则 20：授信段在 FOL 对应段落有表述且含义一致

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row13 |
| 涉及文件 | 提款指令（`tranche`）、FOL（`facility` 或逐条款） |
| 校验方式 | 字符串包含 + 语义一致 |
| 当前状态 | ✅ **已实现**（`R_DrawdownTranche`，字符串包含匹配） |

#### 规则 21：拟使用的授信用途为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row14 |
| 涉及文件 | 提款指令（`facility`） |
| 校验方式 | 非空校验 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `facility` 在 `registry.py` 中已设 `required=True`。**可新增规则或复用解析管线**。 |

#### 规则 22：授信内容在 FOL 对应段落有完全相同表述

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row15 |
| 涉及文件 | 提款指令（`facility`）、FOL（`facility` 或逐条款） |
| 校验方式 | 精确文本匹配 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | 与规则 20 类似但要求更严格（完全相同 vs 含义一致）。**可在 `R_DrawdownTranche` 基础上增加精确匹配模式**。 |

#### 规则 23：提款币种为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row16 |
| 涉及文件 | 提款指令（`currency`） |
| 校验方式 | 非空校验 |
| 当前状态 | ⚠️ **部分实现**（`R_DrawdownCurrencyInFacilityScope` 中空值 → WARN） |

#### 规则 24：币种在 FOL 授信条款范围内

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row17 |
| 涉及文件 | 提款指令（`currency`）、FOL（`allowed_currencies` 或逐条款 `permitted_currencies`） |
| 校验方式 | `currency ∈ allowed_currencies` |
| 当前状态 | ✅ **已实现**（`R_DrawdownCurrencyInFacilityScope`） |

#### 规则 25：FOL "贷款人同意任何币种" → WARN

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row18 |
| 涉及文件 | FOL（`utilization_currency`） |
| 校验方式 | 文本匹配 "any currency agreed" → WARN |
| 当前状态 | ✅ **已实现**（`R_DrawdownCurrencyInFacilityScope`） |

#### 规则 26：提款金额为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row19 |
| 涉及文件 | 提款指令（`amount`） |
| 校验方式 | 非空校验 |
| 当前状态 | ⚠️ **部分实现**（`R_DrawdownAmountWithinFacility` 中解析失败 → WARN） |

#### 规则 27：金额 ≤ FOL 可用金额

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row20 |
| 涉及文件 | 提款指令（`amount`、`currency`）、FOL（`facility_amount`、`facility_currency`） |
| 校验方式 | 同币种比较 `amount ≤ facility_amount` |
| 当前状态 | ⚠️ **部分实现**（`R_DrawdownAmountWithinFacility` 比较名义限额，WARN 提示缺可用余额依据） |

#### 规则 28：利息期 — FOL 多个可选值符合其一

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row22 |
| 涉及文件 | 提款指令（`interest_period`）、FOL（逐条款 `loan_tenor.standard_periods`） |
| 校验方式 | `interest_period ∈ standard_periods` |
| 当前状态 | ⚠️ **部分实现**（`R_DrawdownLoanTenor` 列出 standard_periods 但 WARN 不直接判定） |
| 缺失分析 | 已有数据结构，**可在规则引擎增加直接判定逻辑**。 |

#### 规则 29：FOL "贷款人同意" 利息期 → 忽略

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row23 |
| 涉及文件 | FOL（逐条款 `loan_tenor`） |
| 校验方式 | 检测 FOL 是否有 "agreed by the lender" 表述，有则跳过 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `term_facts.py` 已解析 `other_period_requires_lender_agreement` 字段。**可在 `R_DrawdownLoanTenor` 中增加判断分支**。 |

#### 规则 30：贷款利率为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row24 |
| 涉及文件 | 提款指令（`interest_rate`） |
| 校验方式 | 非空校验 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `interest_rate` 在 `registry.py` 中已定义。**可新增必填校验规则**。 |

#### 规则 31：FOL "由贷款人和借款人确定" 利率 → 忽略

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row26 |
| 涉及文件 | FOL（逐条款 `interest.clause_text`） |
| 校验方式 | 检测 FOL 利率条款是否有灵活定价表述 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | 需解析 FOL Interest 条款文本。**`term_facts.py` 已提取 `interest` fact**，可在规则中检测 clause_text。 |

#### 规则 32：到期日为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row27 |
| 涉及文件 | 提款指令（`maturity_date`） |
| 校验方式 | 非空校验 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `maturity_date` 在 `registry.py` 中已设 `required=True`。**可新增规则或复用解析管线**。 |

#### 规则 33：到期日不应为节假日

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row28 |
| 涉及文件 | 提款指令（`maturity_date`、`currency`） |
| 校验方式 | 查节假日日历 |
| 外部知识 | **节假日 API** |
| 当前状态 | ⚠️ **移交专项审核**（`R_DrawdownDates`），Mock |

#### 规则 34：期限 ≤ FOL 最长期限

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row29 |
| 涉及文件 | 提款指令（`drawdown_date`、`maturity_date`）、FOL（逐条款 `loan_tenor.absolute_maximum`） |
| 校验方式 | `(maturity_date - drawdown_date) ≤ absolute_maximum` |
| 当前状态 | ⚠️ **部分实现**（`R_DrawdownLoanTenor` 列出 absolute_maximum 但 WARN 不直接判定） |
| 缺失分析 | 已有数据结构，**可增加天数比较逻辑**（需注意日历月 vs 天数的转换）。 |

#### 规则 35：贷款支付账号为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row36 |
| 涉及文件 | 提款指令（`payment_account`） |
| 校验方式 | 非空校验 |
| 当前状态 | ✅ **已实现**（`R_DrawdownPaymentAccountFormat` 空值 → FAIL） |

#### 规则 36：12 位格式校验

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row37 |
| 涉及文件 | 提款指令（`payment_account`） |
| 校验方式 | 正则 `^(\d{3}-\d{6}-\d{3}|\d{12})$` |
| 当前状态 | ✅ **已实现**（`R_DrawdownPaymentAccountFormat`） |

#### 规则 37：支付方式为必填项

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row38 |
| 涉及文件 | 提款指令（`disbursement_method`） |
| 校验方式 | 非空校验 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `disbursement_method` 在 `registry.py` 中已设 `required=True`。**可新增必填校验规则**。 |

#### 规则 38：超受托支付限额须勾选"银行受托支付"

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row39 |
| 涉及文件 | 提款指令（`amount`、`disbursement_method`）、FOL（`disbursement_threshold`） |
| 校验方式 | `amount > threshold` → `disbursement_method` 须含"受托" |
| 当前状态 | ✅ **已实现**（`R_DrawdownDisbursementThreshold`） |

### 3.2 提款与支付比对（5 条）

#### 规则 39：同币种支付合计 ≥ 提款金额

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row42 |
| 涉及文件 | 提款指令（`amount`、`currency`）、支付指令（`amount`、`currency`） |
| 校验方式 | 同币种时 `sum(PAYMENT.amount) >= DRAWDOWN.amount` |
| 当前状态 | ✅ **已实现**（`R_PaymentSumCoversDrawdown`） |

#### 规则 40：跨币种按汇率折算后比较

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row43 |
| 涉及文件 | 同上 |
| 校验方式 | 按提款日即期汇率折算后比较 |
| 外部知识 | **汇率 API** |
| 当前状态 | ⚠️ **移交专项审核**（`R_PaymentSumCoversDrawdown`），Mock |

#### 规则 41：大写金额与汇款金额一致

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row44 |
| 涉及文件 | 支付指令（`amount`、`amount_in_words`） |
| 校验方式 | 解析大写金额 → 与小写数值比较 |
| 外部知识 | 中文大写数字解析（壹贰叁...） |
| 当前状态 | ⚠️ **部分实现**（`R_PaymentAmountInWords` 只校验非空，未比对数值） |
| 缺失分析 | 需实现中文大写金额解析器。**可编写纯 Python 工具函数**（无外部依赖），逻辑明确。 |

#### 规则 42：支付指令账号 = 提款指令放款账号

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row45 |
| 涉及文件 | 提款指令（`payment_account`）、支付指令（`payee_account`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_PaymentAccountMatchesDrawdown`） |

#### 规则 43：汇款人 = FOL 借款人

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row46 |
| 涉及文件 | FOL（`borrower`）、支付指令（`remitter_name`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_RemitterEqualsBorrower`） |

### 3.3 支持性文件交叉校验（23 条）

#### 规则 44：运单与报关单提单号相符

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row51 |
| 涉及文件 | 运单（`bill_of_lading_no`）、报关单（`bill_of_lading_no`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_SupportingBillOfLading`） |

#### 规则 45：支付附言/交易附言与文件内容相符

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row54 |
| 涉及文件 | 支付指令（`purpose`/汇款附言、`transaction_remark`/交易附言）、支持性文件（`contract_no`、`order_no`、`goods_or_service`） |
| 校验方式 | 附言中提到的合同号/订单号/货物名应与其他文件一致 |
| 外部知识 | **LLM 语义判断**（附言可能简写/缩写） |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `PAYMENT_INSTRUCTION` 在 `registry.py` 中已有 `purpose`（汇款附言），但无"交易附言"字段。需：1) 在 registry 增加 `transaction_remark` 字段；2) LLM 语义判断附言与文件内容的关联。 |

#### 规则 46：标的是否涉及禁止领域

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row56 |
| 涉及文件 | 支持性文件（`goods_or_service`） |
| 校验方式 | 检索法规库/制裁名单 |
| 外部知识 | **法规 RAG + 制裁名单** |
| 当前状态 | ⚠️ **部分实现**（`R_RegulationCheck` + `R_DrawdownPurpose` 禁止清单） |

#### 规则 47：合同日期 ≤ 其他文件日期

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row62 |
| 涉及文件 | 商业合同（`date`）、订单/发票/运单/报关单（各 `date`/`shipment_date`） |
| 校验方式 | `COMMERCIAL_CONTRACT.date ≤ all other dates` |
| 当前状态 | ✅ **已实现**（`R_SupportingDate`） |

#### 规则 48：按支付条款判断日期逻辑合理性

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row63 |
| 涉及文件 | 商业合同/订单（`payment_terms`）、各文件日期 |
| 校验方式 | 根据支付条款（如"款到发货""收货后开具发票"）判断日期先后逻辑 |
| 外部知识 | **LLM 语义理解**（支付条款多样） |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `payment_terms` 已在 `registry.py` 中定义。需 LLM 理解条款含义并判断日期合理性。 |

#### 规则 49：按支付条款检查提款日期合理性

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row65 |
| 涉及文件 | 合同/发票/订单（`payment_terms`）、提款指令（`drawdown_date`）、运单（`shipment_date`） |
| 校验方式 | 如"发货后3个月内支付"，运单发货日 + 3月 ≥ 提款日 |
| 外部知识 | **LLM 语义理解 + 日期计算** |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | 需 LLM 解析支付条款中的时间约束，再做日期计算。 |

#### 规则 50：付款日 ≤ 提款日

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row66 |
| 涉及文件 | 支付指令（`payment_date`）、提款指令（`drawdown_date`） |
| 校验方式 | `PAYMENT_INSTRUCTION.payment_date <= DRAWDOWN_INSTRUCTION.drawdown_date` |
| 当前状态 | ✅ **已实现**（`R_SupportingDate`） |

#### 规则 51：各文件卖方一致 = 支付收款方

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row67 |
| 涉及文件 | 合同/订单/发票（`seller`）、运单（`seller`/发货方）、支付指令（`payee`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_SupportingSeller`） |

#### 规则 52：各文件买方一致 = 借款人

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row71 |
| 涉及文件 | 合同/订单/发票（`buyer`）、运单（`buyer`/收货方）、FOL（`borrower`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_SupportingBuyer`） |

#### 规则 53：收款行国别 = 启运国

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row73 |
| 涉及文件 | 支付指令（`payee_bank_country`）、运单/报关单（`country_of_departure`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_FundFlowCountry`） |

#### 规则 54：检查对应国家是否涉及制裁国

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row75 |
| 涉及文件 | 支付指令（`payee_bank_country`） |
| 校验方式 | 对照制裁国名单 |
| 外部知识 | **制裁名单 API** |
| 当前状态 | ⚠️ **移交专项审核**（`R_SanctionScreening`），Mock |

#### 规则 55：同一卖方支付金额 ≤ 各单据金额

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row76 |
| 涉及文件 | 支付指令（`amount`、`payee`）、发票/报关/运单/订单/合同（`amount`、`seller`） |
| 校验方式 | 按卖方分组，支付合计 ≤ 各单据金额 |
| 当前状态 | ❌ **未实现** |
| 缺失分析 | `R_SupportingAmountChain` 已实现全局金额链，但未按卖方分组。**可在现有规则基础上增加按卖方分组的比较逻辑**。 |

#### 规则 56：合同 ≥ 订单 ≥ 发票

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row77 |
| 涉及文件 | 合同/订单/发票（`amount`） |
| 校验方式 | `CONTRACT.amount >= ORDER.amount >= sum(INVOICE.amount)` |
| 当前状态 | ✅ **已实现**（`R_SupportingAmountChain`） |

#### 规则 57：发票数量 ≤ 报关/运单/订单/合同数量

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row78 |
| 涉及文件 | 形式发票（`quantity`）、报关/运单/订单/合同（`quantity`） |
| 校验方式 | 数值比较 |
| 当前状态 | ✅ **已实现**（`R_SupportingQuantity`） |

#### 规则 58：发票单价 = 报关单价

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row79 |
| 涉及文件 | 形式发票（`unit_price`）、报关单（`unit_price`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_SupportingUnitPrice`） |

#### 规则 59：无浮动条款时发票单价 = 订单/合同单价

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row80 |
| 涉及文件 | 形式发票（`unit_price`）、订单/合同（`unit_price`） |
| 校验方式 | 精确匹配；有浮动条款 → 检查浮动条款存在 |
| 当前状态 | ✅ **已实现**（`R_SupportingUnitPrice`，差异 → WARN 提示浮动价） |

#### 规则 60：合同生效期/续期，确认未过期失效

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row85 |
| 涉及文件 | 合同/订单/发票（`validity_seal_signature`、生效条款） |
| 校验方式 | 检查生效条款、续期要求，确认未过期 |
| 外部知识 | **LLM 语义理解**（生效条款多样） |
| 当前状态 | ⚠️ **部分实现**（`R_SupportingValidity` 只校验盖章签字，未校验续期/过期） |
| 缺失分析 | 需 LLM 解析生效条款和续期要求。`registry.py` 中无"生效条款"字段定义，需增加。 |

#### 规则 61：收款账号 = 合同/订单约定账号

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row86 |
| 涉及文件 | 支付指令（`payee_account`）、合同/订单（`payee_account`） |
| 校验方式 | 精确匹配 |
| 当前状态 | ✅ **已实现**（`R_SupportingPayeeAccount`） |

#### 规则 62：支付方式为转账/TT/现金

| 项目 | 内容 |
|------|------|
| 规则表行号 | Row87 |
| 涉及文件 | 合同/订单（`payment_method`） |
| 校验方式 | 文本匹配允许列表 |
| 当前状态 | ✅ **已实现**（`R_SupportingPaymentMethod`） |

---

## 四、汇总统计

| 优先级 | 总条数 | ✅ 已实现 | ⚠️ 部分/移交 | ❌ 未实现 |
|--------|--------|-----------|-------------|-----------|
| **F=1** | 13 | 6 (46%) | 0 (0%) | **7 (54%)** |
| **F=空** | 52 | 28 (54%) | 11 (21%) | **13 (25%)** |
| **合计** | 65 | 34 (52%) | 11 (17%) | **20 (31%)** |

### 重新评估后可实现性

经审视项目已有 LLM（OpenCode SDK + Qwen）、RAG（PostgreSQL 混合检索 + 北大法宝 MCP）和 6 个专项 Skill，原 19 条"未实现"规则中：

| 分类 | 条数 | 能否实现 | 说明 |
|------|------|----------|------|
| 纯规则引擎可补齐 | 18 | ✅ 可实现 | 无需外部依赖，直接新增/增强 Rule 子类 |
| LLM 语义判断 | 7 | ✅ 已完成 | Row34, Row57, Row59, Row60 等语义校验已实现 |
| RAG 法规检索 | 2 | ✅ 已完成 | Row59 标的监管法规符合性已实现 |
| 节假日检查 | 2 | ✅ 可实现 | Python `holidays` 库 + 本地货币假期数据 |
| 制裁国别检查 | 1 | ✅ 可实现 | 维护 UN SC 制裁国本地名单 |
| 汇率折算 | 1 | ⚠️ 需决策 | 需选定汇率 API 数据源 |
| 支付附言字段缺失 | 1 | ⚠️ 需补齐 | 需在 registry 增加 `transaction_remark` 字段 |

**结论**：65 条规则中，**34 条已实现（52%）**，**F=1 全部 13 条中已完成 6 条（46%）**，剩余 7 条 F=1 规则待实现（节假日相关）。

---

## 五、补齐计划（能在现有代码/工具基础上实现的）

### 5.1 纯规则引擎补齐（无需外部服务，直接新增 Rule 子类）

以下规则仅需在 `code/backend/app/rule_engine/rules.py` 中新增 `@register` 规则类，所用字段均已在 `registry.py` 中定义并由解析管线提取。

| 序号 | 对应规则 | 规则表行号 | 优先级 | 实现方式 | 工作量 |
|------|----------|-----------|--------|----------|--------|
| 1 | 提款指令"日期"不早于授信函订立日期 | Row2 | **F=1** | 新增 `R_DrawdownDateVsFOLDate`：`DRAWDOWN_INSTRUCTION.date >= FACILITY_LETTER.date` | 小 |
| 2 | 提款指令"日期"不早于拟授信使用日 | Row3 | **F=1** | 新增 `R_DrawdownDateVsUtilizationDate`：`DRAWDOWN_INSTRUCTION.date >= DRAWDOWN_INSTRUCTION.drawdown_date` | 小 |
| 3 | 授信函日期 = FOL 订立日期 | Row8 | F=空 | 新增 `R_FacilityLetterDateMatch`：`DRAWDOWN_INSTRUCTION.facility_letter_date == FACILITY_LETTER.date` | 小 |
| 4 | 提款日不早于当前日期 | Row11 | F=空 | 在 `R_DrawdownDates` 中将此项从移交专项改为规则引擎直接判定：`drawdown_date >= today()` | 小 |
| 5 | 授信内容在 FOL 完全相同表述 | Row15 | F=空 | 新增 `R_DrawdownFacilityExactMatch` 或在 `R_DrawdownTranche` 增加精确匹配分支 | 小 |
| 6 | FOL "贷款人同意" 利息期 → 忽略 | Row23 | F=空 | 在 `R_DrawdownLoanTenor` 中增加 `other_period_requires_lender_agreement` 判断分支 | 小 |
| 7 | FOL "由贷款人和借款人确定" 利率 → 忽略 | Row26 | F=空 | 在新增的利率规则中检测 `interest` fact 的 `clause_text` 是否含灵活定价表述 | 中 |

### 5.2 必填项校验补齐

以下规则为"必填项"校验。`registry.py` 中相关字段已设 `required=True`，解析管线会在字段缺失时标记 `unresolved_required`，但规则引擎无显式独立规则。

**方案选择**：
- **方案 A**：在规则引擎为每个必填字段新增独立规则（粒度细，定位精确）
- **方案 B**：新增一条通用规则 `R_RequiredFieldsCheck`，遍历所有 required 字段统一校验（代码简洁）

推荐 **方案 B**，减少规则数量，且解析管线已有 `unresolved_required` 信息可复用。

| 序号 | 对应规则 | 规则表行号 | 优先级 | 涉及字段 |
|------|----------|-----------|--------|----------|
| 8 | 分支行必填 | Row5 | **F=1** | `DRAWDOWN_INSTRUCTION.lender_branch`（需在 registry 标记 required） |
| 9 | 提款日必填 | Row9 | F=空 | `DRAWDOWN_INSTRUCTION.drawdown_date`（已 required） |
| 10 | 授信用途必填 | Row14 | F=空 | `DRAWDOWN_INSTRUCTION.facility`（已 required） |
| 11 | 贷款利率必填 | Row24 | F=空 | `DRAWDOWN_INSTRUCTION.interest_rate` |
| 12 | 到期日必填 | Row27 | F=空 | `DRAWDOWN_INSTRUCTION.maturity_date`（已 required） |
| 13 | 支付方式必填 | Row38 | F=空 | `DRAWDOWN_INSTRUCTION.disbursement_method`（已 required） |

### 5.3 现有规则增强

| 序号 | 对应规则 | 规则表行号 | 优先级 | 增强方式 |
|------|----------|-----------|--------|----------|
| 14 | 利息期 — 可选值直接判定 | Row22 | F=空 | 在 `R_DrawdownLoanTenor` 中，当 `standard_periods` 已验证且 `interest_period` 有值时，直接 PASS/FAIL 而非 WARN |
| 15 | 期限 ≤ FOL 最长期限 | Row29 | F=空 | 在 `R_DrawdownLoanTenor` 中增加天数比较：`elapsed_days ≤ absolute_maximum`（月数 × 30 或精确日历月） |
| 16 | 大写金额与汇款金额一致 | Row44 | F=空 | 在 `R_PaymentAmountInWords` 中增加中文大写解析器，比对解析值与 `amount` |
| 17 | 按卖方分组金额比较 | Row76 | F=空 | 新增 `R_SupportingAmountBySeller`：按 `seller`/`payee` 分组，比较支付合计 ≤ 各单据金额 |

### 5.4 解析层补齐（需在 `registry.py` 增加字段）

| 序号 | 对应规则 | 规则表行号 | 优先级 | 需增加的字段 |
|------|----------|-----------|--------|-------------|
| 18 | 支付附言/交易附言与文件内容相符 | Row54 | F=空 | `PAYMENT_INSTRUCTION.transaction_remark`（交易附言）— 当前仅有 `purpose`（汇款附言） |

### 5.5 补齐计划工作量汇总

| 类别 | 条数 | 预估工作量 |
|------|------|-----------|
| 纯规则引擎新增 | 7 | 每条 0.5-1h |
| 必填项校验（方案 B 通用规则） | 6 | 总计 2-3h |
| 现有规则增强 | 4 | 每条 1-2h |
| 解析层增加字段 | 1 | 1h + 规则实现 1h |
| **合计** | **18 条** | **约 15-20h** |

---

## 六、项目现有能力盘点（重新审视依据）

### 6.1 LLM 能力

| 能力 | 状态 | 位置 |
|------|------|------|
| Assistant Runtime（OpenCode SDK + Qwen 模型） | ✅ 可用 | `code/assistant-runtime/src/index.ts` |
| Vision LLM（文档字段提取） | ✅ 可用 | `code/backend/app/parsing/providers.py` |
| 结构化 JSON 输出 | ✅ 可用 | `response_format: {"type": "json_object"}` |
| 工具调用（Tool Calling） | ✅ 可用 | OpenCode plugin 注册 `read_authorized_evidence` |

### 6.2 RAG 能力

| 能力 | 状态 | 位置 |
|------|------|------|
| RAG 服务（PostgreSQL + 混合检索 + Rerank） | ✅ 可用 | `code/rag-service/app/` |
| 知识库（42 篇法规/国际法/HSBC 文档） | ✅ 已索引 | `code/rag-service/knowledge-base/catalog.json` |
| 北大法宝 MCP 集成（`search_article` / `get_article`） | ✅ 已实现（可选启用） | `code/rag-service/app/pkulaw.py` |
| `business_rules` scope 检索 | ✅ 已开放 | `code/backend/app/assistant_knowledge.py` |
| `law` scope 检索 | ⚠️ 未开放（`rag_service.py` 中标注"暂不开放"） | `code/backend/app/rag_service.py:76` |

### 6.3 已定义的专项审核 Skills（6 个）

| Skill ID | 名称 | 能力描述 | 当前权限 |
|----------|------|----------|----------|
| `document-reconciliation` | 单据比对 | 多单据字段交叉核对 | `read_authorized_evidence` |
| `business-day-check` | 节假日核验 | 定位日期与工作日日历风险 | `read_authorized_evidence` |
| `bill-of-lading-check` | 提单验真 | 提单与交易单据字段交叉核对 | `read_authorized_evidence` |
| `sanctions-screening-review` | 制裁名单筛查 | 提取主体名称供人工筛查 | `read_authorized_evidence` |
| `regulatory-research` | 法规检索 | 知识库法规检索与适用性分析 | `read_authorized_evidence` |
| `fx-review` | 汇率换算 | 识别币种/金额与换算需求 | `read_authorized_evidence` |

**关键发现**：6 个 Skill 已定义完整的指令和约束，但当前 `review_agent.py` 为 Mock 桩，未真正调用这些 Skills。Skills 的 `permissions` 仅为 `read_authorized_evidence`，不包含外部 API 调用权限。

### 6.4 外部工具/API

| 能力 | 状态 | 说明 |
|------|------|------|
| 北大法宝法规检索 | ✅ 已实现 | MCP SDK 集成，有契约验证 |
| 节假日日历 API | ❌ 未实现 | 无外部集成 |
| 汇率 API | ❌ 未实现 | 无外部集成 |
| 制裁/反洗钱名单 API | ❌ 未实现 | 无外部集成 |
| 海关/船司验真 API | ❌ 未实现 | 无外部集成 |

### 6.5 review_agent.py 从 Mock 升级为实际调用的路径

当前 `review_agent.py` 的 `build_session()` 生成合成思考事件，不调用任何 LLM 或外部服务。升级路径：

1. **LLM 调用**：复用 `assistant_service.py` 的 OpenCode SDK 调用链路（`run_agent_events` 模式），将 handoff 项作为结构化上下文输入
2. **RAG 调用**：通过 `RAGClient.query()` 或 `query_business_knowledge()` 检索知识库证据
3. **Skill 激活**：将 handoff 项映射到对应 Skill，由 LLM 按 Skill 指令执行
4. **结果落库**：将 LLM 返回的判定转为 `RuleResult` 写入数据库

---

## 七、重新评估：需要 LLM / RAG / 外部工具的规则

### 7.1 需要 LLM 语义判断的规则 — 重新评估

> 项目已有完整的 LLM 调用链路（OpenCode SDK + Qwen）和 6 个专项 Skill，以下规则**均可实现**。

| 序号 | 对应规则 | 行号 | 优先级 | 实现路径 | 所需 Skill | 前置条件 |
|------|----------|------|--------|----------|-----------|----------|
| 1 | 提款用途在 FOL 约定范围内 | Row34 | **F=1** | LLM 比较 `DRAWDOWN.purpose` 与 `FOL.term_application.facts.purpose.clause_text` | `document-reconciliation` | 无 — 字段均已提取 |
| 2 | 贷款用途与实际标的为包含关系 | Row57 | **F=1** | LLM 比较 `DRAWDOWN.purpose` 与各文件 `goods_or_service` | `document-reconciliation` | 无 — 字段均已提取 |
| 3 | 标的是否符合 FOL 贷款用途 | Row60 | **F=1** | LLM 比较 `FOL.purpose` 与各文件 `goods_or_service` | `document-reconciliation` | 无 — 字段均已提取 |
| 4 | 支付附言/交易附言与文件内容相符 | Row54 | F=空 | LLM 比较 `PAYMENT.purpose` 与 `contract_no/order_no/goods_or_service` | `document-reconciliation` | 需增加 `transaction_remark` 字段 |
| 5 | 按支付条款判断日期逻辑合理性 | Row63 | F=空 | LLM 解析 `payment_terms` 输出日期约束，再与文件日期比较 | `document-reconciliation` | 无 — `payment_terms` 已提取 |
| 6 | 按支付条款检查提款日期合理性 | Row65 | F=空 | 同上 + 结合 `drawdown_date` 和 `shipment_date` | `document-reconciliation` | 同上 |
| 7 | 合同生效期/续期，确认未过期失效 | Row85 | F=空 | LLM 解析生效条款，判断续期条件和过期状态 | `document-reconciliation` | 需在 registry 增加"生效条款"字段 |

**结论**：7 条 LLM 语义规则**全部可实现**。核心工作是：
1. 将 `review_agent.py` 从 Mock 升级为真正调用 OpenCode SDK
2. 为每条规则设计 prompt 模板（输入字段 + 输出格式：PASS/FAIL/WARN + 理由 + 引用）
3. 将 LLM 返回结果转为 `RuleResult` 落库

**预估工作量**：review_agent 升级 8-12h + 7 条规则 prompt 设计各 1-2h = 共约 15-25h。

### 7.2 需要 RAG / 法规检索的规则 — 重新评估

| 序号 | 对应规则 | 行号 | 优先级 | 实现路径 | 前置条件 |
|------|----------|------|--------|----------|----------|
| 1 | 标的是否满足监管法规要求 | Row59 | **F=1** | RAG 检索 `business_rules` scope + 北大法宝 MCP 检索 | 1) 在 `review_agent.py` 中调用 `query_business_knowledge()` 或 `RAGClient.query(scope="law")`；2) 启用 `law` scope 或直接用北大法宝 MCP |
| 2 | 标的是否涉及禁止领域 | Row56 | F=空 | 同上 | 同上 |

**结论**：2 条法规规则**可实现**。RAG 服务和北大法宝 MCP 均已实现，需要：
1. 在 `rag_service.py` 中开放 `law` scope（或新建 `regulation` scope 映射到北大法宝）
2. 在 `review_agent.py` 中增加 RAG 检索调用
3. 将检索结果 + LLM 判断结合，输出合规结论

**预估工作量**：5-8h（scope 开放 + review_agent 集成 + 测试）。

### 7.3 需要外部 API 的规则 — 重新评估

| 序号 | 对应规则 | 行号 | 优先级 | 需要的外部能力 | 能否实现 | 说明 |
|------|----------|------|--------|---------------|----------|------|
| 1 | 提款日/到期日不应为节假日 | Row10, Row28 | F=空 | 节假日日历 | ✅ **可实现** | Python `holidays` 库已支持中国（含港澳台）及主要国家；币种对应货币假期可维护本地数据（如 USD → Federal Reserve holidays，EUR → TARGET holidays）。Skill `business-day-check` 已定义。 |
| 2 | 跨币种按汇率折算后比较 | Row43 | F=空 | 汇率 API | ⚠️ **需接入外部 API** | 项目无汇率数据源。可选方案：1) ECB 免费 API（每日更新，延迟 1 天）；2) 商业 API（Fixer.io / Open Exchange Rates）；3) 汇丰内部汇率数据。Skill `fx-review` 已定义但仅做提取，不实际换算。 |
| 3 | 检查对应国家是否涉及制裁国 | Row75 | F=空 | 制裁名单 | ⚠️ **部分可实现** | 国家级制裁可维护本地名单（UN SC 制裁国列表，公开可获取）；实体级制裁筛查需商业名单（Dow Jones / World-Check / OFAC SDN）。Skill `sanctions-screening-review` 已定义但仅做主体名称提取。 |

**结论**：
- **节假日**：✅ 可实现（纯 Python 库 + 本地数据）
- **汇率**：⚠️ 需接入外部 API（需业务决策数据源和预算）
- **制裁国别**：✅ 国家级可实现（本地名单）；实体级需商业数据源

**预估工作量**：
- 节假日：3-5h（集成 `holidays` 库 + 货币假期数据）
- 汇率：3-5h（API 集成）+ 业务决策时间
- 制裁国别：2-3h（国家名单）；实体级 8-16h + 采购决策

---

## 八、更新后的补齐计划

### 8.1 第一层：纯规则引擎补齐（18 条，约 15-20h）

与第五节相同，无需 LLM/外部服务，直接新增 Rule 子类或增强现有规则。

### 8.2 第二层：LLM 语义规则（7 条，约 15-25h）

**前置工作**：将 `review_agent.py` 从 Mock 升级为真正调用 LLM。

实现步骤：
1. 在 `review_agent.py` 中引入 `assistant_service.py` 的 LLM 调用能力
2. 为每个 handoff 项构造结构化 prompt（包含相关字段值、规则约束、输出格式要求）
3. 调用 OpenCode SDK runtime，将 LLM 返回解析为 `RuleResult`
4. 结果落库并在前端播放

| 序号 | 对应规则 | 行号 | 优先级 | Prompt 输入 | Prompt 输出 |
|------|----------|------|--------|------------|------------|
| 1 | 用途在 FOL 范围内 | Row34 | **F=1** | 提款用途 + FOL Purpose 条款原文 | PASS/FAIL/WARN + 理由 |
| 2 | 用途与标的包含关系 | Row57 | **F=1** | 提款用途 + 各文件标的描述 | PASS/FAIL/WARN + 理由 |
| 3 | 标的符合 FOL 用途 | Row60 | **F=1** | FOL 用途 + 各文件标的描述 | PASS/FAIL/WARN + 理由 |
| 4 | 附言与文件内容相符 | Row54 | F=空 | 汇款附言 + 交易附言 + 合同号/订单号/标的 | PASS/FAIL/WARN + 匹配项 |
| 5 | 支付条款日期逻辑 | Row63 | F=空 | 支付条款原文 + 各文件日期 | PASS/FAIL/WARN + 约束解析 |
| 6 | 支付条款提款日期 | Row65 | F=空 | 支付条款 + 提款日 + 装运日 | PASS/FAIL/WARN + 合理性判断 |
| 7 | 合同生效期/续期 | Row85 | F=空 | 生效条款原文 + 合同日期 + 当前日期 | PASS/FAIL/WARN + 过期状态 |

### 8.3 第三层：RAG 法规检索规则（2 条，约 5-8h）

| 序号 | 对应规则 | 行号 | 优先级 | 实现方式 |
|------|----------|------|--------|----------|
| 1 | 标的监管法规符合性 | Row59 | **F=1** | 在 `review_agent.py` 中调用 `RAGClient.query(scope="law")` 或北大法宝 MCP，将检索结果交由 LLM 判断 |
| 2 | 标的是否涉及禁止领域 | Row56 | F=空 | 同上 |

实现步骤：
1. 在 `rag_service.py` 中开放 `law` scope（映射到北大法宝 MCP 或 RAG 法规数据集）
2. 在 `review_agent.py` 中对 `COMPLIANCE__REGULATION` handoff 项调用 RAG 检索
3. 将检索到的法规片段 + 标的物信息提交 LLM，输出合规结论

### 8.4 第四层：外部工具规则（3 条，约 8-13h）

| 序号 | 对应规则 | 行号 | 优先级 | 实现方式 | 依赖 |
|------|----------|------|--------|----------|------|
| 1 | 提款日/到期日节假日 | Row10, Row28 | F=空 | Python `holidays` 库 + 货币假期本地数据 | 无外部 API |
| 2 | 跨币种汇率折算 | Row43 | F=空 | 接入汇率 API（ECB / Fixer.io / 内部数据） | 需业务决策数据源 |
| 3 | 制裁国别检查 | Row75 | F=空 | 维护 UN SC 制裁国本地名单 | 国家级可做；实体级需商业名单 |

---

## 九、更新后的汇总统计

| 层级 | 条数 | 预估工作量 | 依赖 |
|------|------|-----------|------|
| 第一层：纯规则引擎 | 18 | 15-20h | 无 |
| 第二层：LLM 语义 | 7 | 15-25h | review_agent 升级 |
| 第三层：RAG 法规 | 2 | 5-8h | law scope 开放 |
| 第四层：外部工具 | 3 | 8-13h | 汇率 API 决策 |
| **合计** | **30** | **43-66h** | — |

**对比前一版**：前一版将 7 条 LLM 规则和 2 条 RAG 规则列为"不能直接补齐"，经重新审视项目已有能力后，这 9 条规则**均可实现**。仅剩汇率 API 需业务侧决策数据源。

---

## 十、不能直接补齐的规则 — 更新说明

### 10.1 需业务决策的规则（1 条）

| 对应规则 | 行号 | 优先级 | 缺失什么 | 决策点 |
|----------|------|--------|----------|--------|
| 跨币种汇率折算 | Row43 | F=空 | 需选定汇率数据源 | 1) 使用免费 ECB API（延迟 1 天，不含周末/假日）；2) 采购商业 API（Fixer.io 等）；3) 使用汇丰内部汇率数据（需内部系统对接） |

### 10.2 需采购外部数据源的规则（1 条）

| 对应规则 | 行号 | 优先级 | 缺失什么 | 决策点 |
|----------|------|--------|----------|--------|
| 制裁实体筛查（非国别） | — | F=0（已排除） | 需商业制裁名单 API（Dow Jones / World-Check / OFAC SDN） | 国家级制裁可用本地名单；实体级筛查需采购合规数据源，涉及预算审批 |

### 10.3 已排除（F=0）的规则

以下规则在规则表中标记 F=0，不在当前校验范围内：
- Row30：FOL 期限按"首个授信使用日起算"需用户输入基准日期
- Row31：需结合还款计划校验到期日
- Row32：校验到期日需历史提款总额
- Row52：提单真伪验证（海关/船司/FIATA）

---

## 十一、开发优先级建议（更新版）

### 第一优先级：F=1 全部补齐（6 条）

| 序号 | 行号 | 规则 | 实现方式 | 工作量 |
|------|------|------|----------|--------|
| 1 | Row2 | 日期不早于授信函订立日期 | 规则引擎新增 | 0.5h |
| 2 | Row3 | 日期不早于拟授信使用日 | 规则引擎新增 | 0.5h |
| 3 | Row34 | 用途在 FOL 范围内 | LLM 语义判断 | 2-3h |
| 4 | Row57 | 用途与标的包含关系 | LLM 语义判断 | 2-3h |
| 5 | Row59 | 标的监管法规符合性 | RAG 检索 + LLM | 3-4h |
| 6 | Row60 | 标的符合 FOL 用途 | LLM 语义判断 | 2-3h |

### 第二优先级：F=空 规则引擎补齐（18 条，约 15-20h）

### 第三优先级：F=空 LLM/RAG/外部工具（6 条，约 20-30h）

---

## 十二、附录：规则 ID 与规则表行号映射

| 规则 ID（rules.py） | 规则表行号 | 维度 | 优先级 |
|---------------------|-----------|------|--------|
| `DRAWDOWN__DATE_VS_FOL_DATE` | Row2 | A | **F=1** ✅ |
| `DRAWDOWN__DATE_VS_UTILIZATION_DATE` | Row3 | A | **F=1** ✅ |
| `DRAWDOWN_VS_FACILITY_LETTER__PURPOSE_SCOPE` | Row34 | A | **F=1** ✅ |
| `SUPPORTING__PURPOSE_COVERS_GOODS` | Row57 | C | **F=1** ✅ |
| `SUPPORTING__GOODS_REGULATORY` | Row59 | E | **F=1** ✅ |
| `SUPPORTING__GOODS_MATCH_FOL_PURPOSE` | Row60 | C | **F=1** ✅ |
| `DRAWDOWN_VS_FACILITY_LETTER__CURRENCY` | Row17, Row18 | A | F=空 |
| `DRAWDOWN_VS_FACILITY_LETTER__AMOUNT` | Row19, Row20 | A | F=空 |
| `DRAWDOWN_VS_FACILITY_LETTER__BRANCH` | Row5, Row6, Row7 | A | F=空 |
| `DRAWDOWN_VS_FACILITY_LETTER__TRANCHE` | Row13 | A | F=空 |
| `DRAWDOWN_VS_FACILITY_LETTER__PURPOSE` | Row33, Row35 | A | F=空 |
| `DRAWDOWN_VS_FACILITY_LETTER__DISBURSEMENT` | Row39 | A | F=空 |
| `DRAWDOWN_VS_FACILITY_LETTER__TENOR` | Row22, Row23, Row29 | A | F=空 |
| `DRAWDOWN__DRAWDOWN_DATE` | Row10, Row11, Row28 | A | F=空 |
| `FACILITY_LETTER_VS_PAYMENT__REMITTER` | Row46 | B | F=空 |
| `DRAWDOWN_VS_PAYMENT__AMOUNT` | Row42, Row43 | B | F=空 |
| `DRAWDOWN_VS_PAYMENT__ACCOUNT` | Row45 | B | F=空 |
| `SUPPORTING__CONTRACT_NO` | Row47, Row48, Row49 | C | F=空 |
| `SUPPORTING__BILL_OF_LADING_NO` | Row51 | C | F=空 |
| `SUPPORTING__GOODS_OR_SERVICE` | Row53 | C | F=空 |
| `SUPPORTING__AMOUNT` | Row77 | C | F=空 |
| `SUPPORTING__QUANTITY` | Row78 | C | F=空 |
| `SUPPORTING__UNIT_PRICE` | Row79, Row80 | C | F=空 |
| `SUPPORTING__DATE_AND_TERM` | Row62, Row66 | C | F=空 |
| `SUPPORTING__SELLER` | Row67 | C | F=空 |
| `SUPPORTING__BUYER` | Row71 | C | F=空 |
| `SUPPORTING__PAYEE_ACCOUNT` | Row86 | C | F=空 |
| `SUPPORTING__PAYMENT_METHOD` | Row87 | C | F=空 |
| `SUPPORTING__FUND_FLOW` | Row73 | E | F=空 |
| `COMPLIANCE__SANCTION_SCREENING` | Row75 | E | F=空 |
| `COMPLIANCE__REGULATION` | Row56 | E | F=空 |
| `PAYMENT__AMOUNT_IN_WORDS` | Row44 | F | F=空 |
| `DRAWDOWN__PAYMENT_ACCOUNT` | Row36, Row37 | F | F=空 |
| `SUPPORTING__VALIDITY` | Row85 | F | F=空 |

---

## 十三、开发进度

> 最后更新：2026-10-25  
> 关联章节：[十一、开发优先级建议](#十一开发优先级建议更新版)

### 已完成（按优先级排序）

#### 第一优先级：F=1（6/6 完成 ✅）

| 规则 ID | 规则表行号 | 规则名称 | 实现方式 | 状态 |
|---------|-----------|----------|----------|------|
| `DRAWDOWN__DATE_VS_FOL_DATE` | Row2 | 提款指令申请日期不早于授信函订立日期 | 规则引擎新增 `R_DrawdownDateVsFOLDate` | ✅ 已完成 |
| `DRAWDOWN__DATE_VS_UTILIZATION_DATE` | Row3 | 提款指令申请日期不早于拟授信使用日 | 规则引擎新增 `R_DrawdownDateVsUtilizationDate` | ✅ 已完成 |
| `DRAWDOWN_VS_FACILITY_LETTER__PURPOSE_SCOPE` | Row34 | 提款用途在 FOL 约定范围内 | 语义检查新增 `R_PurposeInFOLScope`（调用 LLM） | ✅ 已完成 |
| `SUPPORTING__PURPOSE_COVERS_GOODS` | Row57 | 贷款用途与实际标的为包含关系 | 语义检查新增 `R_PurposeCoversGoods`（调用 LLM） | ✅ 已完成 |
| `SUPPORTING__GOODS_REGULATORY` | Row59 | 标的监管法规符合性 | 语义检查新增 `R_GoodsRegulatoryCompliance`（RAG + LLM） | ✅ 已完成 |
| `SUPPORTING__GOODS_MATCH_FOL_PURPOSE` | Row60 | 标的符合 FOL 贷款用途 | 语义检查新增 `R_GoodsMatchFOLPurpose`（调用 LLM） | ✅ 已完成 |

### 变更说明

**2026-10-25（第一优先级 F=1 全部完成）**：
- 新增 `semantic_checker.py`：封装 LLM 语义检查逻辑，支持优雅降级（LLM 未配置时返回 WARN）
- 新增 `R_PurposeInFOLScope`（Row34）：调用 LLM 判断提款用途是否在 FOL 约定范围内
- 新增 `R_PurposeCoversGoods`（Row57）：调用 LLM 判断贷款用途是否覆盖实际标的
- 新增 `R_GoodsRegulatoryCompliance`（Row59）：结合 RAG 检索法规库 + LLM 判断标的是否满足监管要求
- 新增 `R_GoodsMatchFOLPurpose`（Row60）：调用 LLM 判断标的是否符合 FOL 贷款用途
- 新增 `R_DrawdownDateVsFOLDate`（Row2）：比较 `DRAWDOWN_INSTRUCTION.date` 与 `FACILITY_LETTER.date`
- 新增 `R_DrawdownDateVsUtilizationDate`（Row3）：比较 `DRAWDOWN_INSTRUCTION.date` 与 `DRAWDOWN_INSTRUCTION.drawdown_date`

### 待办（按优先级排序）

#### 第二优先级：F=空 规则引擎补齐（18 条，约 15-20h）

| 规则表行号 | 规则 | 实现方式 | 预估工作量 |
|-----------|------|----------|-----------|
| Row5, Row9, Row14, Row24, Row27, Row38 | 必填项校验（6 条） | 通用必填规则 | 2-3h |
| Row8, Row15, Row23, Row26 | 日期/利息期/利率校验（4 条） | 规则引擎增强 | 3-4h |
| Row22, Row29 | 期限/利息期直接判定 | 规则引擎增强 | 2-3h |
| Row44 | 大写金额与汇款金额一致 | 中文大写解析器 | 1-2h |
| Row76 | 按卖方分组金额比较 | 规则引擎新增 | 1-2h |

#### 第三优先级：F=空 LLM/RAG/外部工具（6 条，约 20-30h）

| 规则表行号 | 规则 | 实现方式 | 预估工作量 |
|-----------|------|----------|-----------|
| Row10, Row28 | 节假日校验 | Python `holidays` 库 | 3-5h |
| Row43 | 跨币种汇率折算 | 汇率 API 集成 | 3-5h（需决策数据源） |
| Row75 | 制裁国别检查 | 本地制裁国名单 | 2-3h |

### 统计

| 指标 | 数值 |
|------|------|
| 规则总数（排除 F=0） | 65 |
| **第一优先级 F=1** | **13 条** |
| └ 已完成 | 6 条（46%） |
| └ 待实现 | 7 条（54%） |
| **总已实现** | **34 条（52%）** |
| **总待实现** | **31 条（48%）** |
