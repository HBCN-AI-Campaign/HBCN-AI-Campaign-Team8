# 第8套受控评测：最终交付

全部模型调用结束后已完成独立离线审计、评分、两张PNG视觉核验及共享根目录复制。

- [审核架构受控评测报告_20261031.md](final-s8-serial-v4-20261030T165241Z/审核架构受控评测报告_20261031.md)
- [审核架构受控评测总结_20261031_判断与覆盖.png](final-s8-serial-v4-20261030T165241Z/审核架构受控评测总结_20261031_判断与覆盖.png)
- [审核架构受控评测总结_20261031_时间与用量.png](final-s8-serial-v4-20261030T165241Z/审核架构受控评测总结_20261031_时间与用量.png)
- [审核架构受控评测数据_20261031.csv](final-s8-serial-v4-20261030T165241Z/审核架构受控评测数据_20261031.csv)
- [审核架构受控评测数据_20261031.json](final-s8-serial-v4-20261030T165241Z/审核架构受控评测数据_20261031.json)
- [审核架构受控评测来源索引_20261031.csv](final-s8-serial-v4-20261030T165241Z/审核架构受控评测来源索引_20261031.csv)

A：53题truth/状态均52一致、1不一致；69题实返68，漏项在原争议排除题中。B无独立truth，53题最终状态均未决；C为truth50一致/3未决，状态47一致/6未决。参考只有AI输入逻辑核对，16争议排除；全案无专家/完整原件金标，不报全案准确率。

A/B/C全案均86项，状态分布及来源检查详见最终报告。单次串行实际缓存不等；历史受干扰/失败运行单列。成本为公开价假设情景，不是账单。B原始OCR适配器不代表生产前置字段链，C生成极性问题保留审计。

[最终交付核验](final-s8-serial-v4-20261030T165241Z/final-validation.json)、[共享目录路径与哈希](final-s8-serial-v4-20261030T165241Z/shared-delivery.json)。本会话新增模型/OCR调用0；未提交、推送、部署或写网站任务。

## 历史冻结交接正文（以下进展状态已被最终交付覆盖）

# 第8套基准交接（冻结 20261030-v1）

当前入口：[独立审计报告](当前独立审计报告.md)、[PPT用CSV](comparison-current.csv)、[PPT用JSON](comparison-current.json)。旧小题A/B-corrected/C-corrected及整套A/B/C均已独立核验；旧C小题含429降级，旧并发时延不得排名。serial-v3留为superseded，主要评估待serial-v4受控回执。下文早期进展段保留历史，以本段和execution-status为准；尚未交付最终架构比较。

进展更新：正式A及B-original各69题已独立核验并评分，见[A阶段报告](formal-A/阶段报告.md)、[B-original阶段报告](formal-B/阶段报告.md)及[阶段制图CSV](comparison-stage.csv)。[整套OCR fullcase-A审计](fullcase-A/阶段报告.md)已完成：86/86输出、14待复核、24不适用，153引用中5处块级定位偏差；无金标准确率。B-corrected、C-corrected及其余整套OCR结果仍待完整回执，整体测试未完成。B-original保留链路失败，不作为模型能力结论；修正执行器版本单列，不覆盖旧分数。下文冻结时的“待执行”描述保留为准备期状态，以execution-status.json及阶段报告为当前状态。执行会话和被测模型不得读取评分产物。

执行器纠错：B-original把SecretStr传入客户端，HTTP前TypeError误记invalid_json，不能当69次Jev服务故障；原结果仅为失败实验输出，不参与架构有效性比较，见[纠错记录](formal-B/executor-correction.json)。B-fixed/C须分别绑定正确执行器版本，不能复用原失败结果代表其能力。

本目录仅保存脱敏汇总、来源指针、离线整理与评分代码，不包含业务原文。完整题目、原始旧答案及OCR块位于 `E:/2026_AgentStudy/private-evaluations/set8-20261030/v1/`，不能递归装入被测模型。

冻结清单：[manifest.json](manifest.json)。SHA256：`f0a1692253f535882384f9b2881d041c418b333760f7d87b56a8b3979fa907e9`。源文件或答案改变必须另立版本；不要重跑freeze.py覆盖v1。本地lfc脏工作区只读使用，未切分支、提交、推送、部署或操作任务。

## 给执行会话

模型只可访问manifest中 **4个** `model_input_allowlist` 文件；不向模型提供本README、报告、评分代码、答案、争议、旧回执、运行日志或Git历史。目录隔离是调用方必须执行的上下文隔离约定，不是操作系统权限隔离。

| 私有model-input文件 | 用途 | 注意 |
|---|---|---|
| probes.json | 原有S8的69题；仅case_key/state/proposition | 保留原样输入；不是整套原始OCR，不能充当端到端测试 |
| rules.json | Excel真实E2:E87及A:G完整上下文 | 86规则，不是86个独立finding；含原有备注，不附历史答案 |
| originals.json | 7份54页源PDF路径与哈希 | 是授权竞赛材料，目录自称编造、公司名称已更改 |
| fullcase-ocr.json | 全部54页原始OCR块、顺序、坐标 | 本次匹配均为历史Paddle缓存；不能说是本次TextIn调用或新版OCR质量测试 |

整套组装仅使用fullcase-ocr/rules及必要原件，不能拼入probes中的答案式字段摘要。模型自主检索制度能力按现行授权保留，留查询与失败记录，不人为制造额外门槛。审核日期固定为历史评测日期2026-10-25，避免日期题随运行日变化；若改为当前审核日须另立版本。

返回接口见[scoring-schema.json](scoring-schema.json)。`truth`是原命题是否成立，`status`是合规四态；禁止用途命题中truth=true对应风险，不能将false一律判成风险。case_key由数据集、原序号、原ID组成，原ID重复不覆盖、不改写原题。实际调用原始请求/响应保存在私有目录，公共回执只留路径、哈希和脱敏统计。

## 给独立评分者

完整旧题和答案原样在private `sources/`；独立参考在 `grader-only/reference-answers.json`，哈希已入manifest。公共[reference-answers.json](reference-answers.json)不含题目/原文，但包含答案，**同样禁止被测模型访问**。

53题仅获本次AI独立给定输入逻辑核对（11计算、42语义），16题争议排除；无人类业务专家签认，0题宣称原件完整核验。不能将文件自称“人工标注”升级成专家金标。53题参考覆盖率53/69；原件确认覆盖率0/69。全套86规则和38历史finding独立金标覆盖目前均为0，准确率必须为空。

```powershell
python docs/evaluations/set8-20261030/benchmark/score.py <私有真实receipt.json> <本目录下独占评分输出目录>
```

评分器校验manifest/input/答案哈希、真实执行声明、未知或重复case_key；execution.phase必须明确pilot/evaluation，pilot禁止正式评分。执行声明仍须用原始回执独立核验，不能把JSON自报completed当真实调用证明。未决及漏答保留在eligible分母，同时另报已决准确率和覆盖率；争议不算错也不算对。证据页码/摘录必须另核，不因status正确就计证据正确。已收到单题A/B路径pilot，仅规范接口、不评分；正式批量真实回执尚未收到，当前 **待执行/待评分**；没有模型排名、性能结论或网站验收结论。

报告及制图数据：[中文报告](中文报告.md)、[summary.json](summary.json)、[ppt-data.csv](ppt-data.csv)。源证据：[source-inventory.json](source-inventory.json)、[ocr-page-provenance.json](ocr-page-provenance.json)、[rule-map.json](rule-map.json)。差异与争议：[disputes.csv](disputes.csv)。补充评分口径见[scoring-policy.md](scoring-policy.md)。
