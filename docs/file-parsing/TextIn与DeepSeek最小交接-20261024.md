# TextIn主路与历史模型请求交接（图像能力结论已纠正）

> **历史记录及纠错（2026-10-26）**：本文保留当时请求/适配记录；此前“DeepSeek图片请求获准、已证明多模态”的推论错误，撤销。现行文字DeepSeek、图像qwen3.8-flash，不能因HTTP200认定读图能力。历史像素/候选采用门槛不再作为字段落表闸门。现行规范见[全链路共识](../integration/全链路AI自主初判共识-20261026.md)。

工作树：`C:/Users/28462/.codex/worktrees/team8-lfc-modules/parser`，分支`lfc-parser`；基线`1a5f0e5`。本轮只交付解析模块；没有修改/重启业务审核工作树或服务，没有推送或写main。

## 用户授权与最小改动

2026-10-24用户最新授权TextIn xParse为主OCR、汇丰Paddle备用，先用现有额度测试一套。此决定替代历史Paddle优先口径；仍保留独立材料上传授权开关，不因凭证存在而允许任意文件外发。当时文档曾把DeepSeek图片请求写为已获准；此授权/能力推论错误，现已纠正为文字DeepSeek、图像qwen3.8-flash。

- `ParserSettings.ocr_provider`默认改为`textin`；既有RoutedOcrProvider负责失败/空页按页回退Paddle，授权拒绝不回退。
- 金额、币种的原文为`(e) 金额：...`、`(d) 币种：...`，现有标签规范化误留`(e)/(d)`导致`VALUE_SOURCE_MISMATCH`。只允许枚举紧邻已登记标签时去除，不删任意前缀、不猜数字。用途登记原表完整标签，同一响应可保留原文并正常验证。
- 补充收款银行Country/Territory上下文、支付指令右侧付款账号、多层用途选项说明。依据共享`05开发过程材料/字段识别（授信部分）.xlsx`，由架构师完整读7sheet及3张内嵌图后交接；此表是业务映射，不是准确率金标。公司与国家类型冲突不照抄，原件不存在或mask遮挡不伪装为OCR漏识别。
- 模型错误不再统一吞为`SEMANTIC_REQUEST_FAILED`：HTTP状态、超时、传输错误、空正文、无效JSON分别有稳定安全错误码；不保存上游正文/凭证。每次调用重置usage，避免失败重复计算旧Token；新usage支持缓存Token记录。

## 真实服务及适配前后证据

原件为共享第八套4页`提款指令 - 编造完.pdf`，SHA256 `92b7f929523a2dbe9b100b4546db450cc8b8c398ba5d0d0d9c09c7c50044d1ab`。本轮复用本树`code/backend/parser_data/evaluation/set8-ocr-only/textin/ocr`中4页TextIn缓存，**新增OCR/TextIn请求0、重试0**，没有重跑整套54页。

2026-10-24 18:32–18:34北京时间，使用现有助手运行配置中的百炼端点/Key，`deepseek-v4.1-flash`文本2次、图片2次，4次均成功，正文非空，无静默换模型。图片分批为第1–3页及第4页。模型耗时分别8.563、4.047、15.360、4.297秒，合计32.267秒；不是OCR性能或浏览器全流程耗时。输入19916、输出2996 Token；当时适配器未保存缓存细分，实际命中未知，按全部未命中及忙时输入¥2/百万、输出¥8/百万保守估算¥0.0638，实际租户账单未知。OCR费用新增0。

忽略目录原始证据：`code/backend/parser_data/evaluation/set8-deepseek-vision-20261024/`下`before.json`、`after.json`、`report.json`及`semantic/*.json`。第一阶段只映射文字，图像候选未启用，0正式字段；第二阶段真实图片复核后5正式字段，未移除像素门槛。

金额/币种/用途适配修复后，使用原始响应中的模型候选与同一OCR重新经过管线校验，**外部模型/OCR调用均0**。最终忽略证据在`set8-deepseek-vision-adapter-20261024/`。8个正式字段为申请日期、授信函日期、币种、金额、提款日、到期日、用途和放款账号；其余仍待核实。适配后结果是冻结响应重验，不能算第二轮真实模型验收。

| 字段 | 最终值/状态 | 原件定位 |
|---|---|---|
| 金额 | 12000000.00 / accepted | 页1，[0.178151,0.444181,0.456303,0.463183] |
| 币种 | CNY / accepted | 页1，[0.178151,0.413302,0.370588,0.431710] |
| 拟提款日 | 2026-10-12 / accepted | 页1，[0.178151,0.320665,0.557983,0.335511] |
| 到期日 | 2026-11-11 / accepted | 页2，[0.152101,0.498812,0.473950,0.513658] |
| 用途 | 货款、技术服务费 / accepted（机器原值保留逗号） | 页2，[0.150420,0.530285,0.697479,0.544537] |
| 借款人姓名 | 原件mask，missing / null | 无可信定位，不补名称 |
| 利息期 / 放款方式 | 模型图像识别为1个月 / 银行受托支付，但正式值仍null | 页1/2真实OCR框；标记字符使整块最低分0.636/0.490，保留LOW_OCR_SCORE |

上述BBox来自原TextIn证据，不生成假框。真实图像已接通，但低分勾选、授信品种/主体、利率等仍未解决，不能宣布整份审核通过。旧业务3次`SEMANTIC_REQUEST_FAILED`没有保留精确HTTP/异常，无法从旧回执倒推根因；本轮4次均成功。新增安全错误分类解决后续可诊断性，不宣称已修复一个未经证实的历史服务根因。

## 消费者启用

消费者自行整合本提交后，在获准第八套范围的服务环境设置：

```dotenv
PARSER_OCR_PROVIDER=textin
PARSER_TEXTIN_UPLOAD_AUTHORIZED=true
PARSER_VISION_MODEL=deepseek-v4.1-flash
PARSER_VISION_IMAGE_ENABLED=true
```

TextIn凭证由已有用户级`TEXTIN_APP_ID`/`TEXTIN_SECRET_CODE`注入进程；DeepSeek由已有助手`.env`的`AI_BASE_URL`/`AI_API_KEY`读取并注入`PARSER_VISION_BASE_URL`/`PARSER_VISION_API_KEY`，不输出值。Paddle备用地址沿用经核实的部署/隧道路径，设置`PARSER_OCR_BASE_URL`；不能猜地址。配置开关默认仍fail-closed，旧进程需由服务所有者安排加载新配置。

复现脚本`scripts/verify_cached_parser_vision.py --source <PDF> --ocr-cache <TextIn缓存目录> --ai-env <受控配置> --output <忽略目录>`绝不请求OCR。已有模型结果再验证必须增加`--replay-from <原始证据目录>`，此模式不读取凭证、无外部调用。不要为看结果重复付费调用。真实材料/缓存不能入Git。

## 验证及下一步

解析相关243项测试：242通过，1跳过（跳过不算通过）；另定向85项通过，与前者有重叠不相加。独立临时SQLite、本机18118启动Uvicorn，`/docs`为200，进程和监听已关闭。首次探测清理临时SQLite时出现Windows文件占用，故该探测命令不是零退出成功；未改业务数据库或服务。使用Bundled Node执行前端构建对应的`tsc -b`和`vite build`均通过（npm不在当前PATH），既有大包告警保留，未改前端源码。

接手会话先核对本提交与用户范围，由业务线自行安排配置接入与真实页面第八套复验；解析侧继续复用已有OCR，仅处理确实仍阻碍关键比较的字段。低置信勾选需有针对性原图/字符证据，不可删除LOW_OCR_SCORE或把候选直接转正式值。第九/十套按差异项随后验收。本轮到此停止写入，不另开优化。
