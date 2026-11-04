# 2026-11-01 公平回归对照：独立评分完成

当前最终指针为 [final-审核架构评测-v2](final-审核架构评测-v2/)：补全两图A/B/C图例，额外C1检查调用/费用未知独立列账。475行CSV、10资源scope、403来源指纹；冻结成绩不变。¥9.056668仅为已记录正式＋失败试运行SDK情景小计，非当日完整新增费用。v1成品保留供追溯，下述v1链接属于历史交付。

已收到执行方明确ALL MODEL CALLS ENDED及两个私有runtime退出交接，完成两个正式首次run的离线原始字节、schema、输入、来源、路由、C命题及固定分母评分。独立评分/出图无新增模型、OCR或网站调用。新测试属于已公开旧标签的回归集，非盲测。旧20261030冻结和最终交付不改，旧草稿成本另列。

最终交付位于 [final-审核架构评测](final-审核架构评测/)：

- [中文报告](final-审核架构评测/审核架构评测报告.md)、[CSV](final-审核架构评测/审核架构评测数据.csv)、[JSON](final-审核架构评测/审核架构评测数据.json)、[来源索引](final-审核架构评测/审核架构评测来源索引.csv)。
- [判断与覆盖PNG](final-审核架构评测/审核架构评测_判断与覆盖.png)、[时间与用量PNG](final-审核架构评测/审核架构评测_时间与用量.png)，均3520×1980，已打开做视觉核验。
- [最终校验](final-审核架构评测/validation.json)：399来源指纹、474 CSV行、271原始步骤、200 runtime输入hash、155 C命题对。正式评分 [A](formal-first-attempt-audit/A.score.json)、[B](formal-first-attempt-audit/B.score.json)、[C](formal-first-attempt-audit/C.score.json) 已经原始出处审计；`scored-formal-first-attempt/`保留早于出处审计的初算，不作为最终指针。

结论：A/B/C均69/69返回、53/53与冻结输入逻辑参考一致（50合规、3分类），16争议事前排除；没有正确数增益。B探针SDK审核23→15次，但新增23次Jev、实际ready/缓存及生产DTO存在差异；受限86规则SDK审核A/B均29次，未节省批次。C增加生成成本，本轮未见正确数或调用数收益。122/2012块受限实验无专家金标、不算全案准确率；生产采纳率未测，不给生产架构最终优劣结论。详见报告。

- [无答案执行契约](公平对照契约.md)：公平范围、极性、证据身份、容量、原始输出/后处理与重试分离。
- [冻结manifest](manifest.json)：仅协调者读取，不给被测模型。
- [规范回执schema](receipt-schema.json)：SDK显式truth、Jev派生系统truth、probe_status和business_status分开。
- [全案共用事实包schema](fullcase-facts-schema.json)：实际提取后另用execution-freeze冻结，不修改本manifest。
- [离线数据校验](validation.json)：69题原state/proposition及摘录块逐字一致、无虚构页/BBox、无答案键。
- [评分器](score_regression.py)：已在全局明确结束后实际执行并结合原始回执审计核对，固定69/53/16，不改标签；[审计执行器](audit_formal_runs.py)、[聚合器](build_audited_delivery.py)、[渲染器](render_regression_delivery.py)、[最终校验](finalize_regression_delivery.py)保留可复核入口。
- [正式v2独立冻结审查](execution-freeze-independent-audit.json)：绑定执行freeze `82f751f3db7a870c01d961ac21bcdc66c97b2602837bcf70c0d9a6b0701c22b4`；9项文件及提示哈希相符，23批审核/生成/Jev载荷独立重算吻合，未发现参考答案字段，未打开参考答案或正式模型回执。只通过静态检查，不代表真实调用或成绩通过。
- [共用检索子集方法学](共享检索子集方法学意见.md)：122/2012来源块，保留选择偏倚与覆盖限制；不得改称全案准确率。
- [受限全案静态审查](受限全案静态审查.md)：首次全案冻结发现继承探针null页码说明的协议阻断，已修订为独立公共说明；新v2冻结 `d84758ef2021ff519e883e4ceab8c3e7fcfb9f4cfc42db0cc2f3103b36698792` 的指纹、86规则选块和29批容量独立复核通过，证据见 [v2审查数据](fullcase-freeze-independent-audit-v2.json)。不读取任何答案/结果。
- [生产来源结构独立复核](production-source-shape-independent-audit.json)：离线复现转换后122引用、每规则1–12引用；实验state的顶层documents来源检查为0。B概率表现只属实验路由，生产直接采纳率仍未测；引用字面存在不是语义支持。
- [实验与真实网站验收边界](实验与真实网站验收边界.md)：69题回归、122块受限实验、54页网站审核分别列可比指标和不能推出的结论，核历史页面/接管/机制证据及同候选生产DTO→实际调用→落表/页面的最小补证步骤。仅静态建议，未扩大付费测试；本轮不据受限实验给生产架构最终优劣结论。
- [报告与出图执行入口](报告与出图执行入口.md)：复用旧格式/绘图库，新适配器接独立审计后的聚合bundle；旧空模板仍保留，最终实际数值报告及视觉QA均已完成，未生成占位业绩图。

manifest SHA256：`f09bd662c9ba7caf8b78e72fbff342b9e7a783620754df01247ec6d4c414eca4`。

私有输入：`E:/2026_AgentStudy/private-evaluations/set8-20261101/regression-v1/model-input/`，共四文件。probes-context.json含69原题及完整86源规则；fullcase-ocr.json、rules.json、originals.json原字节复用。独立参考位于隔离grader-only，禁止执行模型访问。53份旧AI输入逻辑标签保留，16旧争议继续排除；不是新专家金标，全案金标仍为空。

探针正式run为`s8-fair-regression-20261101T031346Z`；受限全案正式run为`s8-limited-fullcase-20261101T034804Z`。冻结、静态审查、全局结束后评分顺序已遵守；首次与旧草稿分开，不取最好结果覆盖首次。原始审计summary当时写“semantic_pair_review_pending”的快照保持不改，后续完成的155对语义观察见 [semantic-relation-audit.json](formal-first-attempt-audit/semantic-relation-audit.json)。本目录不复制到共享目录，不制作PPT，不改变运行网站或生产代码。
