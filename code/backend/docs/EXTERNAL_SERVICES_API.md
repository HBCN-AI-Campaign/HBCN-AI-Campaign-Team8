# 外部服务接口文档（规则核对 rule_check + 智能审核 review_agent + 审核总结 summary_agent）

> 面向：外部服务开发同事（rule_check、review_agent 与 summary_agent 为**同一部门、同一服务器、同一端口**，共用 `/health`）
> 调用方：境外贷款单据智能审核平台后端
>   - `backend/app/rule_check_client.py`（规则核对）
>   - `backend/app/review_agent_client.py`（智能审核）
>   - `backend/app/summary_agent_client.py`（审核总结 / 回复邮件生成）
>   - `backend/app/routers/integration.py`（本平台反向提供的查询接口）
> 版本：v2 ·最后更新 2026-10-25

本文档把原 `RULE_CHECK_API.md` 与 `REVIEW_AGENT_API.md` **合并**为一份，
因为这些服务由同一部门同事提供、部署在同一服务器同一端口、共用同一个健康探测接口。

---

## 0. 总览

### 你们（外部服务）需要提供给我们的接口（4 个）

| 方法 | 路径（可配置） | 用途                                   |
| ---- | ------------- | -------------------------------------- |
| GET  | `/health`     | 健康探测（**三项服务共用**；就绪才会被调用）|
| POST | `/rule_check` | 规则核对：传 `task_code`，返回逐条规则结果 |
| POST | `/review`     | 智能审核：传 `task_code`，返回需处理项列表  |
| POST | `/summary`    | 审核总结：传 `task_code`，返回回复邮件草稿  |

### 我们（本平台）反向提供给你们的接口（1 个）

| 方法 | 路径                                               | 用途                                   |
| ---- | -------------------------------------------------- | -------------------------------------- |
| GET  | `/api/integration/tasks/{task_code}/doc-fields`    | 按任务查询全部单据字段（**免鉴权**，内网同机）|

> **关键约定**：三个 POST 都**只传 `task_code`**，请求体里**不再携带任何单据字段**。
> 你们需要单据字段时，用上面我们提供的 `doc-fields` 接口自取（见第 5 节）。

### 数据流

```
审核人点「规则审核」 → 本平台 GET /health → POST /rule_check {task_code}
                                              ↓（你们按需）
                         GET /api/integration/.../doc-fields ← 你们拉字段
                                              ↓
                         返回 RuleResult[] → 本平台落库 + 展示

审核人点「开始智能处理」→ 本平台 GET /health → POST /review {task_code}
                                              ↓（你们按需）
                         GET /api/integration/.../doc-fields ← 你们拉字段
                                              ↓
                         返回 ReviewEvent[] → 本平台落库 + 展示需处理项
```

---

## 1. 健康探测 `GET /health`（两项服务共用）

规则核对 / 智能审核调用前，本平台都会先探一次健康（结果缓存 10 秒），**ready 才会发起 POST**。

- **返回 `200` 即视为就绪**；body 可以为空。
- 若返回 JSON 且带 `status` 字段，则要求其值 ∈ `{ok, ready, up, healthy, 1, true}`（不区分大小写）才算就绪。
- 本平台侧健康探测超时 **3 秒**。

```http
HTTP/1.1 200 OK
Content-Type: application/json

{ "status": "ok" }
```

不通时的降级：
- `rule_check` 不通 → 本平台回退到**内置本地规则引擎**，流程不阻断。
- `review_agent` 不通 → 本平台跳过智能审核（**返回空需处理项**），流程不阻断。

---

## 2. 规则核对 `POST /rule_check`

### 请求头
```
Content-Type: application/json
```

### 请求体（本平台 → 你们）

```json
{ "task_code": "2026-0001" }
```

| 字段        | 类型   | 说明                       |
| ----------- | ------ | -------------------------- |
| `task_code` | string | 任务编号，形如 `2026-0001` |

> 单据字段请调用本平台 `GET /api/integration/tasks/{task_code}/doc-fields`（第 5 节）获取。

### 响应体（你们 → 本平台）

两种形状都兼容：

```json
{ "results": [ /* RuleResult ... */ ] }
```

或直接返回数组：

```json
[ /* RuleResult ... */ ]
```

#### `RuleResult` 对象

| 字段         | 类型    | 必填 | 说明                                                             |
| ------------ | ------- | ---- | ---------------------------------------------------------------- |
| `rule_id`    | string  | 是   | 规则唯一 ID（稳定、用于落库/去重）                                |
| `rule_name`  | string  | 是   | 规则名称（展示用）                                               |
| `dimension`  | string  | 否   | 维度标识，`A`~`F`（见第 4 节）；用于前端归类                       |
| `status`     | string  | 是   | 判定结果，∈ `pass` / `fail` / `warn` / `skip`（见下）            |
| `why`        | string  | 否   | 判定理由（为何通过/不通过）                                       |
| `suggestion` | string  | 否   | 整改建议                                                         |
| `detail`     | array   | 否   | 判定明细行（见下），用于前端表格展示 + 定位原文                   |

`status` 语义：

| 值     | 含义                               |
| ------ | ---------------------------------- |
| `pass` | 通过                               |
| `fail` | 不通过（红线）                     |
| `warn` | 提示/需人工复核                    |
| `skip` | 规则不适用（如所需字段缺失、非必填）|

> 未识别的 `status` 值本平台会**按 `skip` 处理**并记录告警，请务必使用上述四个值。

#### `detail[]` 明细行

每行是一个**数组**，两种长度皆可：

```
[label, value, flag]
[label, value, flag, source]
```

| 位置 | 名称     | 类型   | 说明                                                       |
| ---- | -------- | ------ | ---------------------------------------------------------- |
| 0    | `label`  | string | 明细项名称，如「提款币种」                                   |
| 1    | `value`  | any    | 明细项取值                                                 |
| 2    | `flag`   | string | 该行状态，建议用 `pass`/`fail`/`warn`/`none`               |
| 3    | `source` | object | 可选；用于前端「定位原文」高亮，结构见下                    |

`source` 对象（可选）：

```json
{
  "doc_code": "D1",
  "type_code": "DRAWDOWN_INSTRUCTION",
  "pdf_file": "set_9/drawdown_instruction.pdf",
  "page": 1,
  "bbox": [0.12, 0.30, 0.38, 0.34]
}
```

> 建议：`source` 直接复用 `doc-fields` 接口里对应字段的 `page_no`/`bbox`（再带上 `doc_code`/`type_code`/`pdf_file`），
> 这样前端即可一键跳到原件对应位置高亮。

#### 响应示例

```json
{
  "results": [
    {
      "rule_id": "DRAWDOWN__CURRENCY_IN_FACILITY",
      "rule_name": "提款币种须在授信函允许币种范围内",
      "dimension": "A",
      "status": "pass",
      "why": "提款币种 USD 在授信函允许币种 [USD, CNY] 内",
      "suggestion": "",
      "detail": [
        ["提款币种", "USD", "pass",
          { "doc_code": "D1", "type_code": "DRAWDOWN_INSTRUCTION",
            "pdf_file": "set_9/drawdown_instruction.pdf", "page": 1,
            "bbox": [0.12, 0.30, 0.38, 0.34] }],
        ["授信函允许币种", "USD / CNY", "none"]
      ]
    },
    {
      "rule_id": "DRAWDOWN__AMOUNT_WITHIN_FACILITY",
      "rule_name": "提款金额不得超过授信额度",
      "dimension": "A",
      "status": "fail",
      "why": "提款金额 2,000,000 超过剩余可用额度",
      "suggestion": "核对授信额度或拆分提款",
      "detail": [
        ["提款金额", 2000000, "fail"],
        ["授信额度", 30000000, "none"]
      ]
    }
  ]
}
```

### 超时
本平台侧单次核对超时 **30 秒**，请在此时间内返回。

### 错误处理
- 非 `200` 响应、非 JSON body、或缺少 `results` 列表 → 本平台判定调用失败，
  **自动回退本地规则引擎**，不会把错误透传给用户。

---

## 3. 智能审核 `POST /review`

审核人在任务页点「开始智能处理」时触发，由你们对该任务做研判，产出一系列「需处理项」——
**风险事件 / 人工处理事件 / 执行失败事件**。

### 请求头
```
Content-Type: application/json
```

### 请求体（本平台 → 你们）

```json
{
  "task_code": "2026-0001",
  "feedback": "请语气更正式，并强调需要补充合同金额说明。"
}
```

| 字段        | 类型   | 必填 | 说明                                           |
| ----------- | ------ | ---- | ---------------------------------------------- |
| `task_code` | string | 是   | 任务编号，形如 `2026-0001`                     |
| `feedback`  | string | 否   | 审核人在页面输入的草稿改进意见；首版生成可为空 |

| 字段        | 类型   | 说明                       |
| ----------- | ------ | -------------------------- |
| `task_code` | string | 任务编号，形如 `2026-0001` |

> 单据字段同样调用 `GET /api/integration/tasks/{task_code}/doc-fields`（第 5 节）获取。

### 响应体（你们 → 本平台）

两种形状都兼容：

```json
{ "events": [ /* ReviewEvent ... */ ] }
```

或直接返回数组：

```json
[ /* ReviewEvent ... */ ]
```

#### `ReviewEvent` 对象

| 字段          | 类型   | 必填 | 说明                                                        |
| ------------- | ------ | ---- | ----------------------------------------------------------- |
| `id`          | string | 否   | 事件唯一 ID；缺省时本平台自动编号（`EVT-001` …）             |
| `event_type`  | string | 是   | 事件类型，∈ `risk` / `manual` / `failure`（见下）           |
| `title`       | string | 是   | 事件标题（展示用）                                           |
| `description` | string | 否   | 事件详情                                                    |
| `suggestion`  | string | 否   | 处置建议                                                    |
| `dimension`   | string | 否   | 维度标识 `A`~`F`（见第 4 节），用于前端归类                   |
| `severity`    | string | 否   | 严重度，建议 `high` / `medium` / `low`                       |

`event_type` 语义：

| 值        | 含义          | 说明                                         |
| --------- | ------------- | -------------------------------------------- |
| `risk`    | 风险事件      | 发现风险 / 文件不符                           |
| `manual`  | 人工处理事件  | 需人工判断或外部核实                          |
| `failure` | 执行失败事件  | 工具调用失败等，需触发重试或转人工            |

> 未识别的 `event_type` 本平台会**按 `manual` 处理**，请尽量使用上述三个值。

#### 响应示例

```json
{
  "events": [
    {
      "id": "EVT-001",
      "event_type": "risk",
      "title": "提单金额与合同金额不符",
      "description": "提单显示金额 2,100,000，合同金额 2,000,000，差异 5%。",
      "suggestion": "核对提单与合同金额，确认是否存在多付风险。",
      "dimension": "C",
      "severity": "high"
    },
    {
      "id": "EVT-002",
      "event_type": "manual",
      "title": "收款行所在国需人工核实制裁名单",
      "description": "收款行国家为高风险地区，建议人工核实制裁 / 反洗钱名单。",
      "suggestion": "结合外部名单库人工确认。",
      "dimension": "E",
      "severity": "medium"
    },
    {
      "id": "EVT-003",
      "event_type": "failure",
      "title": "海关联网核验调用失败",
      "description": "报关单联网核验接口超时，未能取得核验结果。",
      "suggestion": "稍后重试，或转人工线下核验。",
      "dimension": "C",
      "severity": "low"
    }
  ]
}
```

### 超时
本平台侧调用超时 **60 秒**（智能审核可能较慢）。

### 错误处理
- 非 `200`、非 JSON、或缺少 `events` 列表 → 本平台视为无需处理项（返回空），**不阻断流程**。

---

## 4. 审核总结 `POST /summary`

审核人在任务详情页点击「重新生成」时触发，用于生成最终回复邮件草稿。本平台会将返回内容保存到 `t_review_summary`，每次生成一版。
另外，审核人点击「开始智能处理」时，本平台在取回 `review_agent` 的需处理项后，也会调用本接口生成第一版邮件草稿并落库。

### 请求体（本平台 → 你们）

```json
{ "task_code": "2026-0001" }
```

### 响应体（你们 → 本平台）

两种形状都兼容：

```json
{
  "title": "【境外贷款单据审核退回】2026-0001 - XX公司",
  "body": "您好，\n\n......",
  "remark": "generated by summary_agent"
}
```

或包一层 `summary`：

```json
{
  "summary": {
    "title": "【境外贷款单据审核通过】2026-0001 - XX公司",
    "body": "您好，\n\n......",
    "remark": "generated by summary_agent"
  }
}
```

兼容字段名：`title` 可用 `subject` 替代；`body` 可用 `content` 或 `mail_body` 替代。

### 错误处理
- 未配置、健康探测不通过、非 `200`、非 JSON、或缺少正文 → 本平台使用本地 mock 生成邮件草稿并落库，不阻断流程。

---

## 5. 维度标识 `dimension`（两个接口共用，均可选）

`rule_check` 的 `RuleResult.dimension` 与 `review_agent` 的 `ReviewEvent.dimension` 共用同一套维度：

| 维度 | 含义（约定）                            |
| ---- | --------------------------------------- |
| A    | 授信层（提款 ↔ 授信函一致性）            |
| B    | 资金拆分（支付 ↔ 提款 / 授信函一致性）    |
| C    | 贸易背景（支付 ↔ 外部单据勾稽）          |
| D    | 跨单据金额/数量/单价链路勾稽              |
| E    | 合规与制裁（盖章、签字、有效期、名单等）  |
| F    | 单据自身格式 / 形式完整性                |

> `dimension` 非必填；留空也可，前端会归到默认分组。

---

## 6. 本平台提供：按任务查询全部单据字段

供你们（两个接口都可用）拉取某任务的全部 `t_doc_field` 做研判。**内网同机调用，免鉴权。**

### `GET /api/integration/tasks/{task_code}/doc-fields`

```bash
curl -s http://<platform-host>:8000/api/integration/tasks/2026-0001/doc-fields
```

响应：

```json
{
  "task_code": "2026-0001",
  "documents": [
    {
      "doc_id": 1,
      "doc_code": "F1",
      "type_code": "FACILITY_LETTER",
      "pdf_file": "set_9/facility_letter.pdf",
      "fields": [
        {
          "field_key": "borrower",
          "field_name": "借款人",
          "field_value": "XX铜版纸制造有限公司",
          "confidence": 0.97,
          "page_no": 1,
          "bbox": [0.12, 0.42, 0.45, 0.46],
          "is_edited": false,
          "source": "ocr"
        }
      ]
    }
  ]
}
```

| 字段（documents[]） | 类型           | 说明                                   |
| ------------------- | -------------- | -------------------------------------- |
| `doc_id`            | int            | 单据主键                               |
| `doc_code`          | string \| null | 单据内部编号，如 `F1` / `D1`            |
| `type_code`         | string         | 单据类型枚举（见第 6 节）               |
| `pdf_file`          | string \| null | 原件 PDF 相对文件名                     |
| `fields`            | array          | 该单据全部结构化字段（见下）            |

| 字段（fields[]） | 类型           | 说明                                   |
| ---------------- | -------------- | -------------------------------------- |
| `field_key`      | string         | 字段键（见第 7 节）                     |
| `field_name`     | string \| null | 字段中文名                             |
| `field_value`    | any            | 字段值（string/number/array/null）     |
| `confidence`     | number \| null | 识别置信度 0~1                          |
| `page_no`        | int \| null    | 所在页（从 1 起）                       |
| `bbox`           | array \| null  | 归一化定位框 `[x0,y0,x1,y1]`            |
| `is_edited`      | bool           | 是否被人工更正过                       |
| `source`         | string         | `ocr` / `manual`                       |

- `404` 表示 `task_code` 不存在。
- 坐标说明：`bbox` 为 `[x0, y0, x1, y1]` 归一化坐标（0~1），`page_no` 从 1 开始。

---

## 7. 单据类型枚举 `type_code`

| `type_code`             | 含义                             |
| ----------------------- | -------------------------------- |
| `FACILITY_LETTER`       | 授信函 / 贷款合同（FOL）          |
| `DRAWDOWN_INSTRUCTION`  | 授信使用申请书（提款指令）        |
| `PAYMENT_INSTRUCTION`   | 支付指令（境外汇款申请书）        |
| `COMMERCIAL_CONTRACT`   | 商业合同                         |
| `COMMERCIAL_ORDER`      | 商业订单                         |
| `WAYBILL`               | 运单 / 提单                      |
| `CUSTOMS_DECLARATION`   | 报关单                           |
| `PROFORMA_INVOICE`      | 形式发票                         |

---

## 8. 各单据类型的字段键（`doc-fields` 返回的 `field_key`）

> 以下为 OCR 提取的字段键参考；实际以 `doc-fields` 接口返回为准（某些字段可能缺失或为 `null`）。

### FACILITY_LETTER（授信函 / 贷款合同）
`borrower` 借款人 · `date` 订立日期 · `latest_date` 最新日期 · `lender_branch` 贷款人分行 ·
`facility` 授信品种 · `facility_amount` 授信额度 · `allowed_currencies` 允许币种(数组) ·
`interest_period` 利息期 · `interest_rate` 利率 · `disbursement_threshold` 受托支付阈值 ·
`term` 授信期限 · `purpose` 资金用途范围

### DRAWDOWN_INSTRUCTION（提款指令）
`date` 申请书日期 · `branch` 分支行 · `referenced_facility_letter_date` 授信函日期 ·
`currency` 提款币种 · `amount` 提款金额 · `tranche` 授信段 · `interest_period` 利息期 ·
`interest_rate` 贷款利率 · `drawdown_date` 拟提款日 · `maturity_date` 到期日 ·
`purpose` 提款用途 · `payment_account` 放款账号 · `disbursement_method` 放款方式

### PAYMENT_INSTRUCTION（支付指令）
`currency` 汇款币种 · `amount` 汇款金额 · `amount_in_words` 金额大写 · `payee` 收款人 ·
`payee_account` 收款账号 · `remitter_name` 汇款人 · `payee_bank_country` 收款行国家 ·
`payment_date` 付款日期

### COMMERCIAL_CONTRACT（商业合同）
`contract_no` 合同号 · `date` 合同日期 · `goods_or_service` 标的货物/服务 · `seller` 卖方 ·
`buyer` 买方 · `amount` 合同金额 · `quantity` 数量 · `unit_price` 单价 · `payment_terms` 付款条款

### COMMERCIAL_ORDER（商业订单）
`order_no` 订单号 · `contract_no` 关联合同号 · `goods_or_service` 标的货物/服务 · `date` 订单日期 ·
`seller` 卖方 · `buyer` 买方 · `amount` 订单金额 · `quantity` 数量 · `unit_price` 单价

### WAYBILL（运单 / 提单）
`contract_no` 合同号 · `order_no` 订单号 · `bill_of_lading_no` 提单号 · `goods_or_service` 货物 ·
`shipment_date` 装运日 · `seller` 发货方 · `buyer` 收货方 · `country_of_departure` 启运国

### CUSTOMS_DECLARATION（报关单）
`contract_no` 协议号 · `bill_of_lading_no` 提单号 · `proforma_invoice_no` 形式发票号 ·
`goods_or_service` 货物 · `date` 申报日期 · `amount` 申报金额 · `quantity` 数量 ·
`country_of_departure` 启运国

### PROFORMA_INVOICE（形式发票）
`invoice_no` 发票号 · `contract_no` 合同号 · `order_no` 订单号 · `goods_or_service` 货物 ·
`date` 发票日期 · `seller` 卖方 · `buyer` 买方 · `amount` 发票金额 · `unit_price` 单价 ·
`payee_bank_country` 收款行国家

---

## 9. 本平台侧配置项（供联调对齐）

本平台通过环境变量（`backend/.env`）指向你们的服务。由于两项服务**同机同端口**，
`RULE_CHECK_BASE_URL` 与 `REVIEW_AGENT_BASE_URL` 通常填成**相同**的值。

| 环境变量                      | 默认值          | 说明                                              |
| ----------------------------- | --------------- | ------------------------------------------------- |
| `RULE_CHECK_BASE_URL`         | （空）          | 服务根地址；**留空 = 不调用，走本地引擎**           |
| `RULE_CHECK_HEALTH_PATH`      | `/health`       | 健康探测相对路径（GET，与 review 共用）            |
| `RULE_CHECK_PATH`             | `/rule_check`   | 规则核对相对路径（POST）                           |
| `RULE_CHECK_TIMEOUT`          | `30.0`          | 核对调用超时（秒）                                 |
| `RULE_CHECK_HEALTH_TIMEOUT`   | `3.0`           | 健康探测超时（秒）                                 |
| `REVIEW_AGENT_BASE_URL`       | （空）          | 服务根地址（通常同上）；**留空 = 不调用，返回空需处理项** |
| `REVIEW_AGENT_HEALTH_PATH`    | `/health`       | 健康探测相对路径（GET，与 rule_check 共用）         |
| `REVIEW_AGENT_PATH`           | `/review`       | 智能审核相对路径（POST）                           |
| `REVIEW_AGENT_TIMEOUT`        | `60.0`          | 调用超时（秒）                                     |
| `REVIEW_AGENT_HEALTH_TIMEOUT` | `3.0`           | 健康探测超时（秒）                                 |
| `SUMMARY_AGENT_BASE_URL`      | （空）          | 服务根地址；**留空 = 使用本地 mock 生成邮件草稿**   |
| `SUMMARY_AGENT_HEALTH_PATH`   | `/health`       | 健康探测相对路径（GET）                            |
| `SUMMARY_AGENT_PATH`          | `/summary`      | 审核总结相对路径（POST）                           |
| `SUMMARY_AGENT_TIMEOUT`       | `60.0`          | 调用超时（秒）                                     |
| `SUMMARY_AGENT_HEALTH_TIMEOUT`| `3.0`           | 健康探测超时（秒）                                 |

联调时请提供：服务根地址（如 `http://10.0.0.5:9000`）及（若非默认）各相对路径。

---

## 10. 联调自测（curl）

```bash
# 健康探测（两项服务共用）
curl -i http://<your-host>:<port>/health

# 规则核对
curl -s -X POST http://<your-host>:<port>/rule_check \
  -H 'Content-Type: application/json' \
  -d '{ "task_code": "2026-0001" }'
# 期望 {"results": [...]}（或 [...]），每条含 rule_id / rule_name / status

# 智能审核
curl -s -X POST http://<your-host>:<port>/review \
  -H 'Content-Type: application/json' \
  -d '{ "task_code": "2026-0001" }'
# 期望 {"events": [...]}（或 [...]），每条含 event_type / title

# 审核总结 / 回复邮件生成
curl -s -X POST http://<your-host>:<port>/summary \
  -H 'Content-Type: application/json' \
  -d '{ "task_code": "2026-0001", "feedback": "请语气更正式" }'
# 期望 {"title":"...", "body":"..."}（或 {"summary": {...}}）

# 你们拉单据字段（调用本平台）
curl -s http://<platform-host>:8000/api/integration/tasks/2026-0001/doc-fields
```
