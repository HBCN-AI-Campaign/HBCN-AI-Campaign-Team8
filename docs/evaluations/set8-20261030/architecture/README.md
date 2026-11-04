# 第八套审核架构对照

本目录只保存隔离评测脚本和脱敏报告；不修改网站任务，不切换分支、不推送部署。完整输入/回执保存在 `E:/2026_AgentStudy/private-evaluations/set8-20261030/v1/`，不进入 Git。执行器不读取评分答案或历史参考结论。

v4 计划调用已于 2026-10-30 18:18:11 UTC 全部结束，私有 runtime 已停止，provider 窗口已释放。正式小题 A 实返 68/69，B/C 各 69/69；全案三条路径各返回 86 项。A 缺项及全案 B Jev HTTP 400/fallback 保留，不能把计划调用结束表述为全部通过。

执行结果见 [执行报告.md](执行报告.md)，逐阶段数据见 [serial-summary.json](serial-summary.json)，全部产物及原始回执清单见 [artifact-index.json](artifact-index.json) 和 [receipt-files.json](receipt-files.json)。独立评分报告、总结 PNG 及评分数据由 benchmark 评分会话保存在 [最终报告目录](../benchmark/final-s8-serial-v4-20261030T165241Z/)。

## 三种路径

| 路径 | 实际执行 | 限制 |
|---|---|---|
| A | 现有网站 SDK runtime 直接审核 | 隔离提示词，不是浏览器端到端 |
| B | 现有 C1 Jev 两端概率路由，中间/失败/无支持引用转 SDK，保留后处理 | 探针无结构化原件引用；全案 raw-OCR 适配不包含生产字段提取，不能冒充完整生产 B |
| C | SDK 生成命题/原文 → 批量 Jev → SDK 最终初判 | 未上线实验适配器；本版所有项都经 SDK 收尾，不能代表只收尾复杂项的成本 |

truth 是原命题真伪，status 是合规四态，二者独立。B 返回协议不提供独立 truth，保持 null，不从 status 或中间概率反推。

## 冻结输入

| 文件 | SHA-256 | 范围 |
|---|---|---|
| manifest | f0a1692253f535882384f9b2881d041c418b333760f7d87b56a8b3979fa907e9 | 白名单及独立评分契约 |
| probes.json | 408459c5b899b8ec7078c8b8b361b7ebac1fedb6b8b358716ad1754245cb88a0 | 69 旧题：17 计算、52 语义 |
| fullcase-ocr.json | 7f6f8f1c2c1438e01990d19db478963df842324de262a690192afa25cbd8e60d | 7 件、54 页历史 Paddle HTTP OCR；未重 OCR |
| rules.json | 7c3d69be3ca95d85998b436b6b737dadce6754194cf0f1da6764bd919352ddf3 | 86 条源 Excel 规则，完整 A:G |
| originals.json | 40560b9c26a7437fc41bbb7666aa623b6a00546927f8711e9ecb4263913d07db | 原件身份清单 |

审查日期固定 2026-10-25。53 题只有独立输入逻辑核对，16 题争议排除，不是原件专家金标。全案 86 规则/38 历史 finding 的专家金标覆盖为 0，不报全案准确率。

## 版本与替代关系

1. B-original 69 次、C-partial 2 次 Jev 客户端误传 SecretStr，在 Authorization 拼接时本地 TypeError，被旧异常分支误记 invalid_json。没有证实 HTTP 发出，不能归因 Jev 服务或用于架构排名。真实 SDK fallback 用量保留为沉没成本。网站原实现正确解包凭证，本轮没有发现网站同类错误。
2. B-fixed 单题正确解包后 Jev HTTP 200、jev-1.14.0；随后因 probe 缺支持引用转 SDK。成功不能归功于只增加诊断的补丁。
3. A-original、B-corrected、C-corrected 各 69 题及 fullcase-v2 曾共享 runtime，C 一批生成 HTTP 429。保留为受干扰观察，不作速度排名；SDK 收尾不代表完整 C 链路执行。
4. serial-v4 见 serial-run-pointer.json。旧在途请求自然结束后，复用项目隔离启动方式建立私有冻结 runtime 源码快照、临时 loopback 端口、随机 token、maxConcurrentRuns=1。先统一 10 题 pilot，再做正式 69 题和全案 A/B/C。同步单请求，每批 ABC/BCA/CAB 轮换，失败保存后停止新增付费，零自动重试。不停止网站或其他用户任务。

serial-v4 同模型、源码、输入、十题分批、worker=1 和缓存政策。结果缓存不复用，不清空 provider cache，记录实际 cache read；不能保证上游共享 Key 无外部负载。旧 readyz 不提供活动计数；新 runtime 独占依据是新进程、私有 token 和单队列 outstanding=0，不虚称旧服务空闲。

## 版本与回执

C1 SHA：f4eaf3b0df24aa270a1ca0b94a27594573bef77ae8006b8e724280fd81826382；assistant_business.py SHA：48097b6c589d8a494fa435fbbf3bee74e0f2d8b00d24ac8b36ebf1eee30388fe。私有 runtime 源码及 Bun 二进制指纹在每个 run 的 environment.json。旧 runtime 二进制指纹未捕获，不补造。

根 input hash 是冻结文件原字节 SHA；逐题 hash 对 case_key/state/proposition 使用排序键及评分约定 JSON 分隔符计算。旧 A 的预计算 hash 只表示请求对象；修正版 SDK/Jev 捕获 request.content 实际字节 SHA。凭证头及凭证摘要不保存。

模型实际返回 DeepSeek deepseek-v4.1-flash、Jev jev-1.14.0。runtime request、provider model stage、Jev HTTP 响应及无响应尝试分别计数。轮换运行的首尾跨度包含其他臂，不能当本臂耗时；十题批次时间不除十冒充单题响应时间。

## 文件

run_serial_v4.py 是当前严格串行调度器，复用保留的 run_serial.py。run_corrected.py/run_c.py/run_fullcase.py 保留旧观察执行器，不要直接重跑覆盖回执。runtime_adapter.py 捕获现有 runs 协议。normalize_corrected.py/audit_fullcase.py/build_artifacts.py 离线派生、不调用模型、不读答案。最终中文报告、逐题/逐规则 CSV/JSON、trace 索引及图表以 serial-v4 独立复核结果为准。

费用分服务 token、公开价情景估算和实际账单未知。参考闲时价输入 ¥1/百万、输出 ¥4/百万、cache read ¥0.1/百万；情景假设 SDK input 不含 cache、output 不含 reasoning，尚未核实供应商计数口径，不能称实付或上界。Jev 单价/账单未知，cost_usd=0 不代表免费。失败、pilot 和原执行器用量保留。


## 真实漏项与断点续跑

v4 正式 A 第二批 HTTP 200，但原始 answer 与 structured 均只有 9/10 项，缺 calc:017:S8-R43。守卫已停止付费队列，原 run.json 失败状态和原始回执保留。经无答案的 schema 核验与架构师授权，resume_serial.py 只继续未执行步骤；已完成阶段按原 SHA、时戳和 token 保留，不重试漏项、不刷分。新实例和相同源码/依赖指纹在 segments/02-resume，聚合状态另写 aggregate-run.json，由 pointer.run_state_file 指向，不覆盖原失败状态。

归一化只导出真实返回项，不补造 null/needs_review 模型行；缺项由 grader 记 missing_response，固定分母保留，并与模型主动待复核区分。expected_count、attempted_count、model_returned、missing_ids、model_output_complete、outcome 单列。分段中断时间、就绪和排队不计入本臂模型调用耗时。最终源码/原始回执的出处以该次 run 私有记录为准。
