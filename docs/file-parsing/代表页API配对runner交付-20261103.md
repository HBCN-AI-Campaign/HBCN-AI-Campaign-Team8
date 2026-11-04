# 代表页 API 配对 runner 交付

状态：**runner 已冻结；本会话仅准备及禁网契约验证，真实调用由唯一 QA 串行执行。QA 首批4次视觉返回已在文末只读核对，未通过准确性验收。** 不接网站解析、不调用 OCR、不操作 PG/队列、不上传54页。本会话没有执行 `--execute`。

新增脚本：`code/backend/scripts/parse_bad_case_pair.py`。未找到适用的既有精确配对工具；`verify_cached_parser_vision.py` 走全 pipeline，未复用其执行入口。新脚本仅封装现有生产视觉 provider、现有区域放大 helper、现有字段 payload 构建/提示/DTO 校验及可选真实 SDK adapter，不新增 Agent 或模型框架。生产 providers/pipeline/registry/facility 全部保持上一轮冻结版本。

## 输入与配对定义

已消费 QA 的私有 `api-pairs-20261103/input-manifest.private.json`：提款 p2 为焦点，p1/p3 为上下文；付款 p1 为焦点。4张原 PNG 均1191×1684，文件与 OCR 摘要经 manifest 校核；对应原 PDF SHA 与获准来源一致。

这份 OCR 是历史 `paddle_http` 原始 Block 列表，**不是11月2日 TextIn 逐请求复刻**。利率页序固定 p2/p1/p3、块数46/50/46；付款 p1块数145。两种图像版本使用完全相同的 OCR、字段定义、系统提示、模型、参数、上下文页序，仅将焦点页原图放大至2382×3368，其余页不变。baseline/enlarged 指当前提示下的原尺寸/放大图，不能理解为重放当时缺失的历史 HTTP 请求，或同时比较旧提示与新提示。

不读独立核对表、gold、用户“选一年”结论或预填答案。正常视觉请求只有固定字段定义、实际 OCR 和图像。新字段 SDK 的 current_value 为 null，使用本次视觉 candidates；旧工作值、旧 SDK reason/reminder 不进入新提示。金额大写不另注入小写金额作答案，真实 OCR 引文中可能包含其所在原表的相邻文字，通用 note 明确不能靠小写反造大写。

### 已准备的私有执行包

本会话准备目录：`C:/Users/28462/AppData/Local/Temp/parse-bad-case-qa-ready-20261103-u7shxj5f`。**其 assistant_business.py 为较早冻结版本，QA 已改用下面的 v3 包，不再用本临时包直接执行。**

- `plan.private.json`：冻结字段定义、提示/源码指纹、输入 provenance、两种图像版本、固定 OCR、页码/图片哈希。
- PNG：脚本保存的8个图像视图，来自4张真实页面；仅焦点图尺度不同。
- plan文件原始字节SHA：`3309246c1cae3f99f9dbf46c7db73a4a52b66576a386d5939caa2e7cb4c122f8`。
- plan规范JSON SHA：`e061cb6d62487035137988b363dc70eab05fcf55611ec0fb5bee57ea13e6b0c8`。

当前 QA 实际包：`C:/Users/28462/.codex/visualizations/2026/10/28/01a18304-6260-7200-be6f-7ebf71f08a3f/set8-ui-20261102/bailian-pair-v3-20261103`。plan文件原始SHA：`b5dfd05733353acdb6cb51bdb9eb6e426531b11a86ed377780c45cc166761abe`。输入 manifest 路径为同一 `set8-ui-20261102/api-pairs-20261103/input-manifest.private.json`，SHA `579c8b5b06e309e02c39df8150bd715e736a9294de63a8f59016e0062a69aec2`。

本次只读核查 v3 plan 的全部源码指纹仍匹配，包括 runner `365d6a…f1cb`、assistant_business.py `50ecf67384bb1d5900cb0029f9b0bcb8dd393bdc4a413d76cd894a5a96df4a04`。它是依赖快照，不授权本会话编辑业务审核文件。若其他负责人之后继续修改该依赖，runner 会按设计拒绝旧包执行；不绕过核查，不将共享文件变动误归 runner。

## QA 执行命令

在 `E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/backend` 执行。凭证沿用 QA 已核实加载的 private backend.env、backend-personal.env、assistant-runtime.env；也可以逐个 `--env-file` 指定其真实路径，只有 `--execute` 会加载，后指定文件覆盖前一个。脚本不打印配置或密钥，不猜私有文件地址。

先只准备/检查，**不联网、不付费**：

```powershell
$pairOut = 'C:/Users/28462/.codex/visualizations/2026/10/28/01a18304-6260-7200-be6f-7ebf71f08a3f/set8-ui-20261102/bailian-pair-v3-20261103'
& .venv/Scripts/python.exe scripts/parse_bad_case_pair.py --out $pairOut
```

第一层，2组×2版本，最多4次生产 Qwen 视觉请求：

```powershell
& .venv/Scripts/python.exe scripts/parse_bad_case_pair.py --out $pairOut --layer vision --execute
```

**这条视觉命令 QA 已实际完成，不要重复执行。** 对应结果文件已有，脚本也会拒绝覆盖。下条命令才是复用已付费视觉结果的字段 SDK 步骤。

第二层，复用刚才视觉返回，最多4次**真实字段 SDK 操作**，不再调用 Qwen，也不额外跑一轮直接 DeepSeek：

```powershell
& .venv/Scripts/python.exe scripts/parse_bad_case_pair.py --out $pairOut --layer semantic --semantic-transport sdk --runtime-url http://127.0.0.1:8091 --reuse-vision "$pairOut/result-vision-all-both.private.json" --execute
```

SDK 修正后调用现有 `run_business_analysis('field_resolution',payload)`，**不传model覆盖**，沿8091实际默认模型，以真实trace核对。payload 的 `field_evidence_instruction` 和 `field_source_context` 来自生产 `resolve_parse_fields` 的离线注入 runner 构建，再限定为当前一个字段。SDK 使用显式8091地址，不落到默认8090；保存真实 `model_trace`。4次 SDK 操作不等于恰好4次底层模型请求，若 SDK 自主工具调用产生多个模型事件，按真实 trace 数及 token 记账。前文两条命令为最初交付记录，v3已执行并出现422后，不重复执行，应使用文末续测命令。

`--case rate` / `--case words` 可只重测一组；`--variant baseline` / `--variant enlarged` 可只重测一个版本。相同结果文件拒绝覆盖；重跑须另建输出包，或先按操作版本留档。两个层的结果文件分别保存，不会因复测某一层而重复跑另一层。

### 其他隔离复测方式

- 只看视觉：`--layer vision`，不调用 SDK，保留失败或 ambiguous，不做准确性自动打分。
- 只看字段 SDK：`--layer semantic --semantic-transport sdk --runtime-url ... --reuse-vision <同包视觉结果>`；输入plan版本不符会拒绝复用。两次命令使用同一私有包即可。
- 不重复新视觉、用历史实际视觉返回：`--layer semantic --reuse-receipt-vision --semantic-transport sdk --runtime-url ...`。只复用预SDK回执中的视觉 candidates，不以最终 SDK 工作值作提示；必须标记这是旧读数，不能当成本次新视觉验收。
- 只测直接百炼字段语义契约：`--layer semantic --semantic-transport direct --reuse-vision ...`。默认 transport 为 direct，使用生产 `_business_instructions` / `_normalize` / `validate_field_resolution`，但**这不是 OpenCode SDK 工具编排验收**。本次 QA 已选择真实 sdk，无需再付费执行 direct。
- `--layer both --semantic-transport sdk --runtime-url ...` 可在同一进程顺序执行两层；分层模式更便于保留中间结果并判断失败。本轮推荐上面的两条独立命令。

## 输出与失败口径

所有输出为私有文件，不写回业务任务或解析缓存：`result-vision-...private.json` / `result-semantic-...private.json`，每个case/version另即时保存 checkpoint。保留原始视觉字段返回、验证后的候选、SDK DTO、语义 payload、真实 SDK trace。

直接 HTTP 请求通过生产 provider 发送。记录实际请求的规范JSON SHA及剔除图片base64后的请求快照，图片以哈希/字节数替代，原图保存在同包；**不保存 Authorization 头**。响应记录HTTP状态、非空响应体/正文、request_id（服务若返回）、response id、实际服务 model、finish_reason、耗时、usage及缓存 token。API若不暴露某项，保留null，不猜造。SDK adapter 没暴露的 HTTP request_id/状态不能由调用者编造，改看真实 SDK error/model_trace；不把配置模型名当作服务观测值。

`status=returned` 只表示目标字段/DTO实际返回；`value_nonempty=false` 可以是合法null，不算模型调用失败，更不代表准确率差。HTTP503、截断、空正文、目标字段缺失、非法DTO分别保留 provider_error/错误类型及可取得的HTTP/finish信息；一层失败不伪装成另一层成功。视觉失败时对应 SDK 跳过，其他独立组/版本仍可继续。退出码0为所有执行层技术返回，2表示设置/执行失败或有跳过；不表示业务验收通过。

公开价估算沿 AGENTS.md：Qwen输入/输出/缓存¥0.8/2.7/0.1每百万；DeepSeek按北京时间忙闲输入/输出/缓存价。未命中输入与缓存命中分别计算，不重复计费；缺usage则费用null。实际租户账单未知；SDK保留原token trace，以运行时 input（非缓存）+cache.read 汇总输入。若运行时换了token口径，应以raw trace校准，不将估算当账单。费用不包含未知外部调用；此runner不调用OCR。

## 离线验证与稳定 SHA

禁网7项契约测试通过，涵盖默认准备不创建HTTP客户端/不读凭证、生产provider实际图片与完整字段说明、A/B只改图像、旧工作值不进语义请求、生产SDK显式8091接缝、usage/缓存费用、HTTP失败/截断/空正文/无字段/非法DTO、禁止结果覆盖。真实manifest另在socket connect被拦截的进程中完成prepare，图像/Block摘要核对及A/B OCR一致断言通过。未发真实HTTP。

测试命令：`.venv/Scripts/python.exe -m unittest tests.test_parse_bad_case_pair_runner -q`；测试本身使用 MockTransport/注入SDK替身，非真实结果。新增文件另做编译及空白检查；限定 `git diff --check` 通过（新增未跟踪文件的尾空格另查）。

| 文件 | SHA256 |
| --- | --- |
| scripts/parse_bad_case_pair.py | `365d6ac61a10e9a71fa89365190f6511501c91af096baba2357656af9c80f1cb` |
| tests/test_parse_bad_case_pair_runner.py | `6cf22d57a5f7cb1563be005d38f17167a94eeeac070ef5101da188345aa697c8` |
| 未改 providers.py | `731e92b1618cfd56889334e1d68aab64930ca861ed09ba7217408598e6bdf424` |
| 未改 pipeline.py | `931fd75d5014d1cdc32d61fb1c9f69039d9262c7d7e2d082b818d68b2b6cba85` |
| 未改 registry.py | `39ca666c405a829f46e952096bc350ca1884f88d0c21552b3d1fb755bd34dcff` |
| 未改 facility.py | `f213b31a48cba01615d0229c2a91a1c8d2b426e0fe76474e4b299689c33da51c` |

后续只根据 QA 真实结果定位修复。图像放大可能仍读不清；本脚本没有自动判“应选一年”或“应排除哪段”的答案，也没有将受测模型返回当作独立金标。

## QA 首批真实视觉：只读复核

来源：v3包 `result-vision-all-both.private.json`，文件SHA `526fdc4648a7ef6da333d675dfe8754eb0571b0826ac7205ceadca255dc4fba5`。本会话只读该文件，未发起任何请求。

四次均有真实 HTTP200、served_model=`qwen3.8-flash`、非空正文、finish_reason=stop及request_id；响应usage含image_tokens，较之前只有应用候选记录的证据更充分。只证明这批新调用，不追溯证明11月2日旧请求。

| 组/版本 | 真实返回 | 诊断意义 |
| --- | --- | --- |
| rate baseline | 1年、另减3%，selected | 本次读数与用户指出的一年一致；单例不能证明整体可靠 |
| rate enlarged | 5年、另减3%，selected | 放大后改判且未保留歧义，与用户核对不符 |
| words baseline | 工作值仍含 AND Forty-six Fens，clear | 未识别划销，不应采纳 clear 作为准确证明 |
| words enlarged | 工作值相同，仍clear | 放大未解决划销判断 |

四次层耗时合计28.629秒，按公开价及服务usage估算¥0.0443799；实际租户账单未知。两组文本输入分别约16.6k、16.2k token，图片输入token随尺度增长；不能断言数字放大一定带来更多有效细节或更好注意力。

**尺度单因素没有解决这两个case；本轮没有对照检验提示改动效果。** rate两次自信给出相反选择，金额两次把删除文字当有效正文，说明服务成功不等于识别成功。真实字段 SDK 是否保留/修正这些读数，等 QA 当前 SDK 返回后单列；SDK输出与网站持久化、业务审核结论必须分开登记，现不声称落站点通过。

最小后续假设：模型可能被OCR印刷串锚定、全页关注不足，或没有把删除线/手写勾与印刷框区分清楚。它们仍是假设，不因此改生产提示为“选1”或按小写重建大写。建议真实局部图覆盖完整选项组/完整金额栏及所有划销笔画；先固定同一局部图和同一通用提示，比较“带相同OCR/不带OCR”以隔离OCR锚定。若比较全页与裁图，OCR开关须保持相同，否则同时改变几何和文字不能称单因素。仅用区域文字提问“描述可见笔画，再判断有效内容”，不透露答案，不自动把未确定变成clear。先由QA按现有小样本实施，不扩本次runner或生产代码。

## SDK422协议修复及最终冻结版本

QA确认首4次SDK请求因runner传入 `model` 被field_resolution协议以422拒绝，均无模型trace/token；这是runner调用错误，不是模型识别失败。本次只去掉runner的覆盖参数，不改生产runtime策略或解析源码。先前runner SHA `365d6a…f1cb` 为真实视觉阶段版本，保留其plan和结果，不回写旧证据。

最终runner SHA256：`67836d79782c47c2e3d3fc18540c6e9c46568a0d43c35a71926065fa9634244f`。

最终隔离测试 SHA256：`d66c3416d3d22a76d2cdf9e80af8527afe7def9831e003ee94fca99a42c84a85`。

**8项禁网测试通过**。新测试精确禁止field_resolution传model参数，覆盖旧plan/视觉结果不修改、只增SDK执行记录、禁止重复Qwen、拒绝未获准变化的视觉生产文件。SDK-only `--resume-sdk` 仅允许runner和assistant_business依赖不同于旧快照，并记录旧/新SHA、当前语义提示哈希及实例URL；视觉文件和视觉提示仍必须匹配。旧vision结果必须精确绑定原plan哈希。不是放开全局版本核查，也不把新语义执行冒充原冻结版本。

QA先定向1项试通（在backend目录、沿用已加载私有凭证）：

```powershell
$pairOut = 'C:/Users/28462/.codex/visualizations/2026/10/28/01a18304-6260-7200-be6f-7ebf71f08a3f/set8-ui-20261102/bailian-pair-v3-20261103'
& .venv/Scripts/python.exe scripts/parse_bad_case_pair.py --out $pairOut --layer semantic --semantic-transport sdk --runtime-url http://127.0.0.1:8091 --reuse-vision "$pairOut/result-vision-all-both.private.json" --resume-sdk --case rate --variant baseline --execute
```

确认技术返回与实际trace模型后，再逐一执行余3项（不再执行all/both，以免重复已成功项）：

```powershell
& .venv/Scripts/python.exe scripts/parse_bad_case_pair.py --out $pairOut --layer semantic --semantic-transport sdk --runtime-url http://127.0.0.1:8091 --reuse-vision "$pairOut/result-vision-all-both.private.json" --resume-sdk --case rate --variant enlarged --execute
& .venv/Scripts/python.exe scripts/parse_bad_case_pair.py --out $pairOut --layer semantic --semantic-transport sdk --runtime-url http://127.0.0.1:8091 --reuse-vision "$pairOut/result-vision-all-both.private.json" --resume-sdk --case words --variant baseline --execute
& .venv/Scripts/python.exe scripts/parse_bad_case_pair.py --out $pairOut --layer semantic --semantic-transport sdk --runtime-url http://127.0.0.1:8091 --reuse-vision "$pairOut/result-vision-all-both.private.json" --resume-sdk --case words --variant enlarged --execute
```

对应输出 `result-semantic-sdk-resume-<case>-<variant>.private.json`，原422结果和视觉结果均不覆盖。`--execute`仅在本节命令中供QA使用，本会话所有测试均禁网/注入替身，没有执行真实SDK、OCR或模型。生产providers/pipeline/registry/facility SHA继续与前表一致。

### 正式单据身份修复：当前最终冻结

QA去掉model override后首项真实SDK已200，38秒、trace实际模型DeepSeek、采用一年并待核，但输入doc_code取自预提交cache而为空。该错误身份回执必须保留，不能算完整出处验收。此次修复只改runner：空doc_code按 `source_sha256 + type_code` 从最终私有回执唯一匹配正式身份；只拷贝doc_code及身份绑定摘要，不拷贝最终字段值、旧答案或说明，多匹配/无匹配拒绝。新prepare和旧plan的SDK-only续测都适用，旧plan/视觉文件不改。

**当前最终runner SHA**：`173130bd9c231cee0d8c0df64faea02ee292767900e4b58d386c8a1a7a7cbfe6`。

**当前最终测试 SHA**：`a2cf55e54177bebded9fe0ab960c8145b6376f2b100cc00e806310df1022e684`。

9项禁网测试通过，新增唯一身份匹配、原输入不变、最终答案不进入请求及歧义身份拒绝。上节 `--resume-sdk` 命令仍适用；已存在的同名执行结果继续拒绝覆盖，QA可沿其外部wrapper复用修复后的 `run_sdk_layer` 并写新文件，不为重跑首项而再次付费调用Qwen。本会话未发真实调用，未修改生产解析文件。

### 金额 case 的独立答案纠偏（覆盖此前划销判断）

架构师只读原图发现，穿过 AND Forty-six Fens 的线与相邻金额/账号格的印刷边界连续，**尚不能证明它是手工划销**。因此前文以“仍含Fens”为识别错误或期望排除该行的判断撤回，金额case的准确性改记为“原件标记性质待独立核清”；模型clear仍不能独立证明准确，但保留该行也不能直接判错。

后续盲图任务必须保留相邻格并通用地区分 table border 与后加的删除笔画，说明连续性、位置和覆盖关系，再判断有效文字；不在请求里预标deleted，不给“必须去掉.46”的答案，不以小写补大写。本轮没有为此改生产提示或再发请求。利率两尺度相反读数的真实观测不变；金额不能继续用未确证的划销金标计错。

### SDK计费计数修正（只改runner，2026-11-03）

本机安装OpenCode core 2.0.32，`node_modules/@opencode/core/dist/chunks/instance-tdstcens.js` 的 `src/session/usage.ts` 明确将 trace.output 映射到visibleOutputTokens、trace.reasoning映射到reasoningTokens，其calculateCost按 `(output + reasoning) * outputPrice` 计费；schema/token-usage.js的total同样分别相加。此本地实现足以确认本runner漏计reasoning，不能按直连HTTP的completion_tokens口径把两者视作已包含关系。源码文件SHA256=`4d2768efe1531d2013fc4264456713c84c372ae5ee04f899200355bef35024ef`。

现在仅SDK汇总加visible_output_tokens与reasoning_tokens明细，completion_tokens为两者之和。直连API已经返回的completion_tokens不再加reasoning，避免重复；缓存read仍只按命中输入计一次。缺usage时费用仍null，实际租户账单未知。只读查看5份已保存SDK回执，cache.write均0；本次估价没有覆盖非零cache.write的单独写入价格，未来该类计价仍需按服务账单核准。

9项禁网契约测试通过，增强断言覆盖SDK可见10+推理30合计40输出、缓存不重复计及直连completion已含推理不再相加。无真实调用；历史结果和估价不回写。首批4次SDK操作实为2/3/2/2个带token模型事件，可见/推理输出分别462/1817、697/2727、457/2603、520/1925；不能把4次SDK操作写成4次模型请求。第一份空doc_code回执仍仅为故障证据。

当前runner SHA256=`baa430237faf9ecc56e425f077b7ef345b2638a50894733a37c59c5c10c1de48`；测试SHA256=`ce173b295573ff6cabca4165289c58c4de58442685a3d5d5739fa1e7c192c7dc`。生产providers/pipeline/registry/facility/assistant_business未改。估价修复不改变真实回执中的模型答案。

### 新crop证据与候选提示方案

完整组选项crop的视觉value含期限、reason描述圈选，但raw_value省略，SDK继而因省略号丢失期限。原始回执SHA、逐层诊断、禁止新增原文符号的通用提示，以及视觉/SDK两个独立变量的候选方案，见[视觉转录与工作值提示最小方案](视觉转录与工作值提示最小方案-20261103.md)。候选方案未修改生产提示；2项离线请求比较通过只证明指令可发送，不宣称真实准确性、独立核实或网站持久化通过。QA继续按现有代表页定向复测，不重复整套OCR。

后续收口：QA分别真实验证后，仅S1原文加入assistant_business的field_resolution指令，SHA=`52af4c63cdf904a099590fadd9c13c580de6d4ea21218b0002a8cc8d3fc7edff`；V1因标记解释不可靠未采用。32项离线回归通过，runner不再改。原候选JSON保留历史快照；SDK-only续测可记录当前semantic prompt/file SHA，视觉文件仍与原plan一致。详见上链接文末交付；本会话不运行新付费请求或活服务，统一网站落值待QA验证。
