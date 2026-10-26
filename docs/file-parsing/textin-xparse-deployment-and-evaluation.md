# TextIn xParse SDK 部署与 OCR 对照

> **用途更正（2026-10-26）**：本页供应商对照和“Paddle主路/opt-in”判断是历史测量与旧决定；现行TextIn主、Paddle备，文字DeepSeek、图像qwen3.8-flash。缓存、授权、费用和真实指标按历史事实保留。字段候选不再经第二轮语义门禁才落值，见[全链路共识](../integration/全链路AI自主初判共识-20261026.md)及[现行解析接口](解析接口快速调用.md)。下文旧部署示例不是本轮执行指令。

状态截至 2026-10-24。本文记录第三套脱敏扫描提款指令的历史对照、第八套同件 Paddle/TextIn OCR-only 与两条 OCR+多模态组合结果，以及 TextIn Python SDK 的 opt-in 部署方式。第八套可复核的有限文本命中指标相同；当前组合实测 Paddle+Qwen 自动接纳更多字段，但 TextIn 组合关闭了低分区域重试。原始 TextIn SDK 回包仍未保存，证据只支持保留 Paddle 为工程默认，不代表对总体准确率作定论。

## 本轮证据

标准答案来自 `tests/fixtures/parser_set3_scanned_drawdown.json`，原件 SHA-256 为 `ee48315ab4d7075211c934543317cefe5279fd791127dc4e3be754ccde099d9b`。我逐页核看了完整 3 页及第 2 页金额放大图：7 个核心字段、2 个真实叉选、1 个遮挡主体保护。该金标标记为工程核验，不是业务人员签字，也不是全业务准确率。

| 方案 | 历史记录结果 | 可得结论 |
|---|---|---|
| 服务器 PaddleOCR `/ocr/analyze` 单独识别 | 当前对 `set3-dd-baseline`、`set3-dd-form-retry`、`set3-dd-verified` 三个缓存目录离线重放一致：3/3 页、151 个文本块、2320 字符；6/7 核心值文字命中（授信函日期未命中），2/2 选项标签出现；provider_calls 为 0 | 这是缓存重评分，不是本轮真实服务调用。相同 OCR 文本在统一评分器下未达到历史记录中的 7/7；纯文字也不能判断叉号是否代表选中 |
| TextIn xParse SDK `0.3.0` OCR-only，`force_engine=textin` + `parse_mode=scan` | 第三套此前摘要称完整3页、64个元素/3287个字符、7/7核心值、2/2选项标签、15.95秒；该样本的原始回包和缓存仍未找到。第八套另有独立实测及规范化逐页缓存，见下文 | 第三套指标仍是历史摘要，不能与Paddle当前缓存重评分严格量化对比；第八套OCR-only评分不能推断勾选状态 |
| PaddleOCR + 既有多模态实验 | 7/7 核心字段自动接纳、错误自动接纳 0；真实勾选 1/2 自动接纳，遮挡主体保持未确认。记录的 54.079 秒含 OCR 1 次新调用/3 次缓存、模型 1 次新调用/2 次缓存 | 该实验中核心字段接纳较完整，另一勾选保持待核实；混合缓存耗时不能当作冷启动或并发性能。该轮模型配置仅作为历史实验记录，当前未获准配置 |
| TextIn OCR + 既有多模态实验 | 7/7 核心字段候选正确、2/2 勾选候选正确；质量关口自动接纳 5/7 核心字段和 1/2 勾选，错误自动接纳 0；耗时 59.53 秒 | 组合能生成正确候选，但自动接纳低于 Paddle 组合；保守待核实是系统关口行为。该轮模型配置仅作为历史实验记录，当前未获准配置 |

第三套缓存统一重评分为 Paddle `6/7`、TextIn 历史摘要 `7/7`；第三套 TextIn 原始回包缺失，不能独立复核。较早的 Paddle `7/7`、147文本块和约67.368秒也没有对应可复核评分文件，不与当前结果混用。第八套两家 OCR-only 规范化缓存由统一评分器重评分均为7/7核心字段文本、2/2选项标签文字命中；这不覆盖全文字符准确率、字段落表、坐标IoU或勾选状态。第八套两条 OCR+Qwen 组合另有同金标、同代码、同视觉模型对照，具体自动接纳差异和缓存/实时请求口径见下文；这仍是一份工程样本，不能说明两家总体性能相同。

第三套历史对照没有可复核的 TextIn 原始回包、请求 ID 或逐页缓存。第八套则已找到规范化逐页 OCR 缓存并完成同金标重评分及 Qwen 组合复核；缓存不是供应商原始回包，也无法追溯请求 ID。本轮没有重复发送任何业务 PDF。开发机能读取本地 SDK 凭据也不代表业务后端服务器进程已配置凭据；部署联调须由服务器运行账户安全注入 `TEXTIN_APP_ID` 和 `TEXTIN_SECRET_CODE`。新真实材料的供应商上传、套餐余量和费用须先获得数据授权并确认后再执行。

## 目标链路

```mermaid
flowchart LR
  PDF[原始PDF及SHA] --> OCR[OCR provider 路由<br/>默认 Paddle；TextIn 显式 opt-in]
  OCR --> N[统一页面证据<br/>文本 / 页码 / 坐标 / 分数]
  OCR -->|TextIn opt-in 且该页失败| PADDLE[Paddle 逐页回退]
  PADDLE --> N
  N --> MAP[单据类别 + 字段字典<br/>归一日期 / 金额 / 币种 / 账号]
  MAP --> G{字段和证据质量关口}
  G -->|勾选、删改、低分或复杂表格| V[阿里云 MaaS 多模态<br/>原页/局部图 + OCR证据]
  G -->|清晰且有原文依据| OUT[系统字段表<br/>规范值 + 原始值 + 位置]
  V --> CHECK{类型、来源、冲突和视觉状态校验}
  CHECK -->|唯一且可核验| OUT
  CHECK -->|模糊、冲突、无证据| HUMAN[待人工核实]
```

OCR 服务是可替换适配器。当前默认只使用 Paddle；将 `PARSER_OCR_PROVIDER=textin` 设为显式 opt-in 时，TextIn 为主、Paddle 仅对失败或无文本页回退，不把两家文本合并。TextIn 真实材料外传还受默认关闭的 `PARSER_TEXTIN_UPLOAD_AUTHORIZED` 门禁；未授权时在读取/创建 SDK 请求前返回 `TEXTIN_UPLOAD_NOT_AUTHORIZED`，不会伪装成普通供应商故障，也不会静默回退 Paddle。视觉模型必须另行通过授权和服务端配置；获准模型未配置时视觉步骤不可调用，所有字段保持证据关口与人工核实策略。

代码中已落地 Paddle 默认 provider、TextIn SDK opt-in provider、统一 `Page`/`Block` 映射和逐页 Paddle 回退。一次样本的四种结果已经可比较，但样本数和许可范围不足以定生产主备。后续若需新材料，先确认上传授权与套餐成本；达到扩样条件后才申请对应配置和验收窗口。

## 固定的 TextIn 对照设置

使用同一原件字节和同一冻结金标，关闭 xParse 的自动/VLM 模式，先测供应商 OCR/扫描解析。记录 SDK 与服务版本、解析配置、成功页数、返回元素类型、页码和坐标、标准值命中、勾选状态、耗时与套餐用量。表格元素数量只作为结构输出指标，不等同于行列或业务字段准确。

官方接口：[Python SDK](https://docs.textin.com/xparse/v1/sdk-python)、[解析配置](https://docs.textin.com/xparse/v1/parse-config)、[同步与异步解析](https://docs.textin.com/pipeline/tutorial/standalone-api-tutorial)。`force_engine="textin"` 选择 xParse 内部的 TextIn 引擎；`engine_params.parse_mode="scan"` 固定扫描解析模式，尽量隔离 OCR 与自动/VLM 模式。`Capabilities` 选择返回哪些结构细节，不负责选择套餐。`parse_mode="auto"` 可能采用自动管线，不作为本轮 OCR 对照；若生产想使用 xParse 自动能力，须另记作独立方案。`scan` 只固定对外模式，供应商内部实现不可见，结果应称 TextIn scan-mode 对照，不宣称底层完全不调用视觉模型。

SDK 调用示例：

```python
from xparse_client import (
    Capabilities,
    EngineConfig,
    ParseConfig,
    Scope,
    XParseClient,
)

client = XParseClient()  # 读取 TEXTIN_APP_ID / TEXTIN_SECRET_CODE
with open("DD notice (masked).pdf", "rb") as source:
    result = client.parse.run(
        file=source,
        filename="DD notice (masked).pdf",
        config=ParseConfig(
            capabilities=Capabilities(
                include_inline_objects=True,
                include_char_details=True,
                include_table_structure=True,
                pages=True,
            ),
            scope=Scope(page_range="1-3"),
            config=EngineConfig(
                force_engine="textin",
                engine_params={"parse_mode": "scan"},
            ),
        ),
    )

print(len(result.elements), result.success_count)
```

返回的元素需按 `page_number` 和坐标映射到本项目 `Page`/`Block` 契约，再交给现有字段归一层。保留原始元素、供应商分数和请求/文档 ID；不能把 xParse 元素数、表格数或其自报置信度直接写成系统字段准确率。

## 安装和部署

SDK 版本 `0.3.0` 在本次临时环境完成了联通验证。发行包带 MIT License，包元数据将其标记为 Beta，并列出 Python 3.9 至 3.12；部署使用固定版本并在目标 Python 环境做启动与解析验收。许可证只适用于客户端代码，不替代 TextIn 云服务的数据处理、额度和业务授权条款。

TextIn SDK 是可选依赖。只有显式启用该 provider 的受控环境才安装：

```powershell
python -m pip install -r requirements-xparse.txt
```

服务端将以下变量放入 backend `.env`（文件受版本控制忽略）或服务管理器的受限环境配置；解析配置以秘密类型读取并显式交给 SDK 的 `SDKConfiguration`，不依赖 SDK 自己搜索当前目录 `.env` 或把凭证写入全局环境。不要提交密钥，不要放进前端或测试样例：

```text
TEXTIN_APP_ID=<服务端配置>
TEXTIN_SECRET_CODE=<服务端配置>
# Credentials alone do not authorize business-material upload.
PARSER_TEXTIN_UPLOAD_AUTHORIZED=false
```

设置 `PARSER_OCR_PROVIDER=textin` 才会选择 TextIn 主路；未设置时默认 Paddle。`PARSER_TEXTIN_UPLOAD_AUTHORIZED`只有在材料范围、处理用途、地域/保留、套餐和费用均有批准证据后才可开启。同步 `client.parse.run` 当前由后台解析 worker 调用，大文件/生产吞吐需要按 SDK 官方异步接口另做限额验收。适配器将 SDK 错误转换为本项目错误码，并沿用文件大小/页数限制；供应商请求ID、版本和耗时留在受控评测结果，不写入 Git。

### 运行配置与进程继承

解析配置从 backend 目录下的 `.env` 加载解析专用设置，进程环境变量优先。Windows 用户级环境变量发生变化后，不会回写到已经启动的 Codex、终端或 Uvicorn 进程；长驻后端继续使用启动时继承的环境快照。配置变更应在受控的新实例中验收，不要为了刷新环境重启正在处理业务审核的共享实例。主站 `/api/health` 只表示应用存活，不返回实际 OCR provider 或视觉模型配置。

OCR 地址 `127.0.0.1:7888` 只在应用与获准的 PaddleOCR 服务位于同一服务器，或本机端口已由固定 SSH 主机指纹隧道转发到该服务时才代表目标 OCR。开发机上同端口可能由另一个本地 OCR 服务占用；其 `/health` 返回 200 不能证明请求经过汇丰云 PaddleOCR。验收时应分别检查隧道/进程归属与目标服务健康状态，禁止仅凭相同端口或健康响应认定接线正确。

实时评测命令必须显式传入 `--ssh-config-env`（读取已固定的主机指纹并建立隧道）或 `--ocr-url`；TextIn 实时评测还必须显式传入 `--authorize-textin-upload`，否则在任何 SDK 请求前退出。脚本不再静默把实时业务样本发往默认本机 `:7888`。`--offline` 重放不需要 OCR 地址，也不会连接 OCR、SSH 或模型服务。

### 本轮门禁与离线复评（2026-10-24）

- `PARSER_TEXTIN_UPLOAD_AUTHORIZED` 默认关闭；TextIn provider 在读入 PDF/页面图像及创建 SDK 请求前检查授权。策略拒绝不会被当作普通服务故障，也不会静默回退 Paddle。
- 以第八套 PDF 执行 `--provider textin --live` 且不传 `--authorize-textin-upload`，命令按 `TEXTIN_LIVE_REQUIRES_EXPLICIT_UPLOAD_AUTHORIZATION` 退出。该验证没有调用 SDK，也没有产生新的 TextIn 额度消耗。
- 第三套 Paddle 缓存从三个已有评测目录离线重放，provider 调用数为 0；三次均为 3/3 页、151 个文本块、6/7 核心值文字命中和 2/2 选项标签文字命中。此项验证的是已有 OCR 缓存与当前评分代码，不是重新调用服务器 OCR。
- 修正 OCR-only 账号评分正则：账号内部可有空格或连字符，但不能跨换行把不同文本行拼接成账号；新增回归测试覆盖该情况。重评分报告现继承冻结金标文件的 `annotation_status` 与 `annotation_version`。
- 进程级清除外部 provider 环境变量后，解析模块 `test_parsing*.py` 为 197 项通过、`test_parser*.py` 为 16 项通过；`compileall` 通过。没有运行百炼生成、Embedding、rerank、Web Search 或图像模型调用。

### 第八套同件记录与 Paddle 多模态复验（2026-10-24）

共享 TextIn 接入说明记录了同一份第八套4页脱敏提款指令：`xparse-client==0.3.0` 的 `scan` 返回4/4页、84个文本元素、2635个字符，耗时13.323秒；7/7核心字段文本及2/2选项标签文字命中。随后对缓存文本执行两次DeepSeek映射，7个字段均有候选、0/7自动接纳。这里的“选项标签命中”只说明文字出现，不代表已判定勾选。

随后用相同原件 SHA-256 `92b7f929523a2dbe9b100b4546db450cc8b8c398ba5d0d0d9c09c7c50044d1ab`、同一 `set8/1.1` 金标，对已缓存的 Paddle OCR 文本执行统一 OCR-only 评分。报告 `parser_data/evaluation/set8-multimodal-20261024/paddle/ocr-only-20261024T030605558868Z.json` 记录4/4页缓存重放、153个文本块、2941字符、7/7核心字段文本命中及2/2选项标签文本命中，`attempted=0`、`completed=0`、`cache_replayed_pages=4`。它没有再次调用服务器 OCR，且评分明确未判断勾选状态。TextIn 的7/7与2/2最初来自共享接入说明中的历史 SDK 调用摘要；之后在解析模块工作树找到该次 `scan` 的规范化逐页缓存，并已使用同一评分器离线复算4/4页、7/7核心字段文本及2/2选项标签文字命中（live calls为0）。缓存不是供应商原始响应，原始 SDK 回包与请求 ID仍缺失。因此两家只在这些有限金标文本命中指标上相同，不能比较总体字符错误率、版面坐标、端到端字段落表或速度。Paddle报告的OCR耗时是缓存读取时间，不与TextIn 13.323秒在线时延比较。

另一次已获用户一次性授权的样本运行使用同一第八套原件、默认Paddle OCR和 `qwen3.8-flash`：OCR 4页请求成功4次，语义模型请求4次成功（两次文字映射、两次图像复核）；全程130.078秒。冻结金标评分为7/7核心字段正确接纳、0错误接纳、7/7有正确页码及合法框，真实勾选2/2正确；全文件15字段仅10个接纳，状态仍为 `needs_review`。本次收尾仅做离线重放，计数为OCR live 0/replay 4、语义 live 0/replay 4；逐字段结果与真实运行相同。

之后完成同一金标下 TextIn+Qwen 的组合评分，但为遵守“同一脱敏原件不重复上传”的约束，OCR输入使用此前 `scan` 的规范化逐页缓存，不是新的 TextIn 请求；Qwen 文字映射和图像复核均为本轮实时请求，4/4成功，实施指纹与 Paddle+Qwen 相同。结果为核心正确接纳7/7、错误0、定位7/7合法；视觉候选正确判断勾选2/2，但最终自动接纳0/2，两个来源文本块分数分别为0.636和0.490并触发 `LOW_OCR_SCORE`，本轮区域重试页数预算为0。全文件接纳8/15，状态 `needs_review`。Paddle+Qwen 对照为勾选2/2、整份10/15。TextIn+Qwen 的102.266秒包含缓存重放与4次实时模型调用；Paddle+Qwen的130.078秒包含4次OCR和4次模型调用，不能比较快慢或成本。TextIn原始供应商回包及请求ID没有留存，但解析工作树保留了用于本次重评分的规范化OCR页缓存。运行摘要与逐字段结果见忽略目录 `parser_data/evaluation/set8-textin-qwen-fullpage-20261024/`。

这表明多模态确实能补足勾选状态候选，但不会覆盖低置信度OCR证据门；区域重试为0时，正确视觉候选仍被要求人工复核。现有单文件证据支持Paddle继续作为默认工程基线、TextIn作为可替换provider；不能宣称任一家在所有业务文件上准确率更高。详见[验收记录](验收记录.md)。

第八套现在有同一解析实现与同一 `qwen3.8-flash` 下的 Paddle+Qwen 和 TextIn缓存+Qwen 质量对照。Paddle路线在本样本多自动接纳两个选项字段；TextIn路线的视觉候选也正确，但低分门控且区域重试关闭，使其保留待复核。TextIn OCR本轮为缓存重放，Paddle OCR来自此前真实运行；两边的语义请求均为真实调用。报告没有逐请求token用量或租户账单，耗时口径也不同。因此结果支持当前默认Paddle的工程选择，不构成总体准确率、成本或生产性能结论。本轮没有再次调用TextIn OCR或Paddle OCR。

### Python SDK 与 REST 的边界

SDK 本身仍通过 HTTPS 调用 TextIn 云端；OCR 不在应用服务器或本机推理。SDK 提供配置模型、同步/异步方法和类型化响应，减少请求封装及响应结构维护。只有当 SDK 没暴露必要的解析参数或供应商原始字段时，才在同一适配器内用 REST；两种调用方式仍是同一 xParse 服务和额度，不代表选择了不同 OCR 产品。

## 选型门槛

1. 已在同一第三套三页脱敏扫描件上跑 Paddle OCR-only、TextIn scan OCR-only，以及各自与同一多模态实验配置的组合；四路数据与单样本边界见上表。
2. 第八套已完成一次用户明确授权的 `qwen3.8-flash` 图像样本验证；这不构成持续生产授权。本轮缓存复验未发起新请求；后续新材料仍须先确认上传范围、套餐和成本，并使用团队确认可用的视觉模型。
3. 若获准扩样，至少再增加一份独立扫描表单，保持同一冻结金标、字段表、视觉模型和接纳门槛，比较错误自动接纳、勾选、证据位置、延迟与费用。
4. 当前工程默认保持 Paddle；TextIn 仅 opt-in 候选。第八套OCR-only有限文本命中均为7/7字段和2/2标签；同模型组合质量结果为Paddle 10/15字段、两个勾选2/2自动接纳，TextIn 8/15字段、视觉候选2/2正确但勾选0/2自动接纳。TextIn组合本轮关闭区域重试且OCR为缓存回放，所以不能把差异解释为供应商总体优劣；仍不足以宣称整体准确率或切换生产主备。
