# 正式FOL v2一次真实SDK与原消费核查（2026-11-04）

根审v2最终包后，按固定320/v3及79来源执行唯一一次正式字段SDK。原adapter DTO无错误，正式ID `FACILITY_LETTER-01:facility_terms` 返回42行，`verification_status=needs_review`，55条引用。原consume_saved零网络消费通过；仅detached对象更新，未写PG。**标题父子归属尚未全过，不因DTO/消费通过或行数宣称抽取全正确。**

执行未加载ROOT v6，未改原19、320、旧v1失败包或原响应；无OCR/视觉/C1/新I09调用、无外层重试。真实readyz为DeepSeek/120000ms，POST HTTP200；原32000输出预算不扩大。adapter133.530秒，持柄全流程178.218秒，未超300秒。工具外层shell/launcher/executor OS均0；runtime在owned主动清理中OS1，remaining为空，最终8097监听0。原SSE、readyz、HTTP、DTO、trace及OS/清理回执均保留。

## 标题、子项与来源

结果后才读取隔离独立预期，并重新查看原FOL物理28–34页7张像素渲染，逐件核原render SHA。评价者曾看历史输出，非盲审或专家裁决；本次未把旧机器答案或评价预期传给模型。

17个原顶层条款组中，严格facility+父标题组合保留16组；42行中35行保留正确顶层标题，7行将Utilization内编号子项提升成clause_heading，形成6种非规范父标题：

| 实际行 | 原页 | 结果问题 |
| --- | --- | --- |
| 16–17 | 30 | Import Utilization下编号2/CIL、3/Reimbursement Finance被当标题 |
| 28–30 | 32 | 承兑Utilization下1/Maximum Tenor、2/Settlement、3/Application被当标题 |
| 31–32 | 32 | 同一4/Other Conditions被当两行标题 |

这些编号/子项名称确实印在原文，但属于Utilization正文层级；不能替代其父标题。原输出中整个“承兑Utilization”父标题组合缺失。评价侧仅定位问题，未修改DTO、工作值或生成“修正后结果”。

按原件人工映射父标题后，17组关键意义均能在返回正文找到：循环贷款Utilization(a)–(c)、RMB/USD普通利息、150%/200%/外币+3%、提前5营业日及同意条件；放款8家公司RMB1000万与另6家公司RMB0两组；进口两项180天、4段利息、文件/许可陈述、费用及违约利息；承兑4子项、Undertakings引言与1–5、0.05%/0.8%费用；贴现仅Purpose/另签主协议。该意义覆盖不抵消7行层级错误，不宣称逐字转录全对或附表以外完整。

p28→29外币违约利息、p30→31美元Reimbursement利息、p32→33 Undertakings均保留跨页后半。p29原生文本层将两家公司片段错置，返回8家公司按原图阅读顺序归并，阈值保留；实际DD借款人/贷款适用性未由此推定。

55条引用均在同页已存来源/原生页找到经Unicode、空白和HTML清理后的文字支持（54条可见于已存块，另1条原生页支持）；这是规范化匹配，不是原HTTP逐字证明。53个BBox均匹配同页原parser登记框，消费后仍53；第29及55条引用无BBox，不能伪造定位。此核验不替代所有框的逐像素定位质量验收。

## 原消费与费用

未改原consume_saved.py，SHA `0b6d67dd29889f77f163a81f9c4a55384abbed51813b3d23696679fb520e55f7`。只在内存将其common.verify绑定v2固定320核验后执行原脚本，原网络阻断保持；真实resolve_parse_fields→apply_document成功消费本次42行，值、needs_review和提醒均保留，原_parsing hash `d2a5d62776be44ebc5ca7aee4dac0d5ac7fb3c85ee9d34e0c38ef79785c560a1`不变，其他19工作值/来源/审计不变。PG写入、真实持久化和UI均未在本会话执行，后续交根现有c01入口。

全原SSE递归核usage/token：观测1个step-finish stop，位于最终assistant_result前；没有I09提交工具提前break那种已知终末用量缺口，但仍只是SSE记录，不是独立provider HTTP计数/租户账单。原trace：input13896、cache-read512、visible output8297、reasoning17714。核已冻结SDK2.0.32实际usage实现：input是非缓存输入，output是可见输出，reasoning须另计；因此可见总输入14408、输出26011、总40419 Token。按既有公开闲价估算本条usage为人民币0.1179912元，实际账单未知，provider costUSD0不代表免费。未为补用量再次调用模型。

同一SDK语义也澄清此前I09条件估算：已观测step小计应为0.004782元（单独加65 reasoning），不是排除reasoning的0.004522；I09终末step可能未捕获，全操作总费用仍未知。另加usage-semantics-addendum，不改其原响应/manifest。

## 证据指纹

原响应目录：`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/qa-01a1a0f4/fol-v3-task2-doc3-prep-20261104-v1/real-once/`。

| 原始/原消费文件 | SHA256 |
| --- | --- |
| adapter-result.private.json | `c80e6214e411227810a436835113f5c606cdeec858deb3334ea476cd94827417` |
| raw-runtime-sse.private.bin | `af05413bb0a6c31153af4f70634ba43aef27cc8249707aee82a021d1a5fcf74f` |
| execution-manifest.private.json | `51e07282c714cd4a917fe28b95d2aedbc78a73aac1cfb7d420d7623a93602b27` |
| 原formal目录 saved-response-consumption.private.json | `0a2e23f77993cd8997362e51e194df8e612af31b192a25ed3eaf1314319493f7` |
| 原formal目录 prepared-after-document.private.json | `79300c6e6f62aac126c4cdd09cdb58ed82da1e4ebf15014b99df872f1519e972` |

v2评价目录：`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/qa-01a1a0f4/formal-fol-sdk-execution-prep-20261104-v2/`。

| 派生核查 | SHA256 |
| --- | --- |
| formal-title-subitem-source-review.private.json | `46c44588aa161aaaae8cd146cefdbd1ed69b3207ea80c5876a0794d97a94eefd` |
| formal-usage-review.private.json | `ad88001012ef337142cea14798cd4794276dc0314299b9d86c786c58637fb1ed` |
| formal-consumption-binding.private.json | `90b27904f0323b3eaac96f705070b4f1549b4c07f1938f02b497159a21e0547c` |
| formal-actual-review-manifest.private.json | `d99d26533a1ddc95ca273bce37b45b12fa2603d59eeb216b0e30c04c61ef8622` |

本轮不重跑模型修标题；原结果以needs_review连同明确问题交根，继续原有独立业务步骤。
