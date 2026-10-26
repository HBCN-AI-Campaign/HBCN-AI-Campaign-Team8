# 解析 Agent 字段提取说明

> **历史取证（2026-10-26标记）**：本页保留当时原表盘点、参考实现或执行结果，非现行流程规范。旧闸门、强制理由、候选仅参考和Paddle主路等表述由[全链路共识](../integration/全链路AI自主初判共识-20261026.md)、[现行架构](文件解析模块架构.md)及[实施规划](实施规划.md)替代；历史通过/失败数不改写，也不证明新页面已通过。

> 源码：`code/backend/app/parse_agent.py`
>
> 解析流程：上传文件 → 调用 OCR 服务 `/file/detailed` 获取全文 + 分块（含置信度、坐标） → 按单据类型提取结构化字段 → 返回 `ParseResult`。
>
> 提款指令和支付指令**优先**调用 OCR 服务 `/extract` 接口做结构化提取；其余单据以及 OCR 失败时的回退，均采用**关键词定位**方式——在 OCR 全文中搜索关键词，取关键词后最近的文本/金额作为字段值，同时附带 OCR 置信度（`confidence`）和原文坐标（`bbox` + `page`）用于前端定位高亮。

---

## 1. FOL 授信函（`FACILITY_LETTER`）

提取函数：`_extract_facility_letter`

| 字段 key | 字段名 | 类型 | 定位关键词 |
|---|---|---|---|
| `borrower` | 借款人 | text | 借款人 / Borrower |
| `lender_branch` | 贷款人分行 | text | 贷款人 / 贷款分行 / Lender |
| `facility` | 授信品种 | text | 授信品种 / 授信类型 / Facility Type |
| `facility_amount` | 授信额度 | currency | 授信额度 / Facility Amount / 授信金额 |
| `allowed_currencies` | 允许币种 | list | 允许币种 / Available Currency / 可提用币种 |
| `term` | 授信期限 | text | 授信期限 / Term / 有效期 |
| `purpose` | 资金用途范围 | text | 资金用途 / 用途 / Purpose |

---

## 2. 提款指令（`DRAWDOWN_INSTRUCTION`）

提取函数：`_extract_drawdown`

优先调用 OCR 服务 `/extract` 接口（依次尝试 `DRAWDOWN_CN` / `DRAWDOWN_EN` / `DRAWDOWN_INSTRUCTION` 三种类型），若 OCR 提取失败则回退到关键词匹配。

| 字段 key | 字段名 | 类型 | 定位关键词 |
|---|---|---|---|
| `currency` | 提款币种 | text | 币种 / Currency |
| `amount` | 提款金额 | currency | 金额 / Amount |
| `tranche` | 授信段 | text | 授信段 / Tranche |
| `drawdown_date` | 拟提款日 | text | 拟提款日 / 提款日 / Utilization Date |
| `maturity_date` | 到期日 | text | 到期日 / Maturity Date |
| `purpose` | 提款用途 | text | 用途 / Purpose |
| `payment_account` | 放款账号 | text | 账号 / Account / 放款指示 |
| `disbursement_method` | 放款方式 | text | 支付方式 / 放款方式 / Disbursement |

---

## 3. 支付指令（`PAYMENT_INSTRUCTION`）

提取函数：`_extract_payment`

优先调用 OCR 服务 `/extract` 接口（`PAYMENT_INSTRUCTION` 类型），失败则回退关键词匹配。

| 字段 key | 字段名 | 类型 | 定位关键词 |
|---|---|---|---|
| `currency` | 汇款币种 | text | 汇款币种 / 币种 / Currency |
| `amount` | 汇款金额 | currency | 金额 / Amount |
| `amount_in_words` | 金额大写 | text | 金额大写 / 大写 |
| `payee` | 收款人 | text | 收款人 / Payee / Beneficiary |
| `payee_account` | 收款账号 | text | 收款账号 / 账号 / Account |
| `remitter_name` | 汇款人 | text | 汇款人 / Remitter / Applicant |
| `payee_bank_country` | 收款行国家 | text | 收款行国家 / Country |
| `payment_date` | 付款日期 | text | 付款日期 / Payment Date |

---

## 4. 商业合同（`COMMERCIAL_CONTRACT`）

提取函数：`_extract_commercial_contract`

| 字段 key | 字段名 | 类型 | 定位关键词 |
|---|---|---|---|
| `contract_no` | 合同号 | text | 合同号 / 合同编号 / Contract No |
| `date` | 合同日期 | text | 合同日期 / 签署日期 / Date |
| `goods_or_service` | 标的货物/服务 | text | 货物 / 标的 / Goods / Commodity |
| `seller` | 卖方 | text | 卖方 / Seller / Supplier |
| `buyer` | 买方 | text | 买方 / Buyer / Purchaser |
| `amount` | 合同金额 | currency | 合同金额 / 总价 / Contract Amount |
| `quantity` | 数量 | text | 数量 / Quantity |
| `unit_price` | 单价 | text | 单价 / Unit Price |
| `payment_terms` | 付款条款 | text | 付款条款 / Payment Terms |

---

## 5. 运单（`WAYBILL`）

提取函数：`_extract_waybill`

| 字段 key | 字段名 | 类型 | 定位关键词 |
|---|---|---|---|
| `contract_no` | 合同号 | text | 合同号 / Contract No |
| `order_no` | 订单号 | text | 订单号 / Order No |
| `bill_of_lading_no` | 提单号 | text | 提单号 / B/L No / Bill of Lading No |
| `goods_or_service` | 货物 | text | 货物 / Goods / Description of Goods |
| `shipment_date` | 装运日 | text | 装运日 / 装船日 / Shipment Date / On Board |
| `seller` | 发货方 | text | 发货方 / 发货人 / Shipper / Consignor |
| `buyer` | 收货方 | text | 收货方 / 收货人 / Consignee |
| `country_of_departure` | 启运国 | text | 启运国 / 装运港 / Port of Loading |

---

## 6. 报关单（`CUSTOMS_DECLARATION`）

提取函数：`_extract_customs_declaration`

| 字段 key | 字段名 | 类型 | 定位关键词 |
|---|---|---|---|
| `contract_no` | 协议号 | text | 合同号 / 协议号 / Contract No |
| `bill_of_lading_no` | 提单号 | text | 提单号 / B/L No |
| `proforma_invoice_no` | 形式发票号 | text | 发票号 / Invoice No / 形式发票号 |
| `goods_or_service` | 货物 | text | 货物 / 品名 / Goods |
| `date` | 申报日期 | text | 申报日期 / 进口日期 / Declaration Date |
| `amount` | 申报金额 | currency | 申报金额 / 成交价格 / Declared Value |
| `quantity` | 数量 | text | 数量 / Quantity |
| `country_of_departure` | 启运国 | text | 启运国 / 原产国 / Country of Origin |

---

## 7. 形式发票（`PROFORMA_INVOICE`）

提取函数：`_extract_proforma_invoice`

| 字段 key | 字段名 | 类型 | 定位关键词 |
|---|---|---|---|
| `invoice_no` | 发票号 | text | 发票号 / Invoice No / PI No |
| `contract_no` | 合同号 | text | 合同号 / Contract No |
| `order_no` | 订单号 | text | 订单号 / Order No |
| `goods_or_service` | 货物 | text | 货物 / Goods / Description |
| `date` | 发票日期 | text | 发票日期 / Invoice Date / Date |
| `seller` | 卖方 | text | 卖方 / Seller / Exporter |
| `buyer` | 买方 | text | 买方 / Buyer / Importer |
| `amount` | 发票金额 | currency | 发票金额 / Invoice Amount / Total |
| `unit_price` | 单价 | text | 单价 / Unit Price |
| `payee_bank_country` | 收款行国家 | text | 收款行国家 / Bank Country |

---

## 字段总数汇总

| 单据类型 | 提取字段数 | 提取方式 |
|---|---|---|
| FOL 授信函 | 7 | 关键词定位 |
| 提款指令 | 8 | OCR `/extract` 优先，回退关键词 |
| 支付指令 | 8 | OCR `/extract` 优先，回退关键词 |
| 商业合同 | 9 | 关键词定位 |
| 运单 | 8 | 关键词定位 |
| 报关单 | 8 | 关键词定位 |
| 形式发票 | 10 | 关键词定位 |
| **合计** | **58** | |
