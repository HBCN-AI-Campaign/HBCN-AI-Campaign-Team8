# 业务审核 bad case 局部 API 结果

2026-11-04。基于run14真实原件/字段及已存规则原判，执行4次既有DeepSeek `run_business_analysis(rule_review)`，共6条SDK模型用量trace；未运行整单C1、网站、业务DB、OCR或部署。旧四次回执完整保留，未覆盖或以mock代替。

| 规则 | 真实基线 → 本轮结果 | 限制 |
|---|---|---|
| R07S02 | CNY被USD额度计价误拒 → 按RMB/USD提用条款局部PASS | 品种对应提醒保留，不等同整案主体/品种已确认 |
| R17S01 | 支付不足FAIL → FAIL，差额11,559,406.54 CNY | 未补造其他支付指令 |
| R14S02 | 声称FOL未约定、不适用 → 按已有受托支付选择在可能条件下均满足给窄PASS | 第二次曾误用12m提款比单笔支付门槛；第三次不再以该比较作为触发依据。实际执行和适用主体仍未核实 |
| R27S01 | 韩国不同写法误报 → 同国PASS | 未验制裁，不引入国别硬编码答案表 |
| R30S01 | 裸数不同提醒 → 第二/三次仍过度确信舍入；第四次needs_review | 主项/子项均保留严格相等及舍入政策未证实；风险理由也保留待核。0.01 CNY/MT×89.860MT=0.89860 CNY，按分约0.90。子项另将440593.46÷89860写成等于4.90311，实际为取位近似，该精度表述仍开放；不再自动第五次 |
| R33S01 | O/A未命中渠道关键词 → 区分账期与渠道、needs_review | 未提供选中T/T来源；历史OCR仅有“电汇T/T”标签，不能证明勾选。按实际规则区分条件未触发与触发证据不明，不强制补业务未要求的渠道 |

源码变更仅`app/business_review/c1_rule_review.py`六项通用语义说明及`c1.py`既有VERSION更新。说明不覆盖rule_snapshot用户已编辑生效的检查条件；不加公差、业务采用阈值、语义后判或新框架。VERSION使将来显式重审不复用旧提示输出，本轮未触发全量重跑。共享assistant_business提示由根会话维护，本提交不包含其变更；实际效果来自问题说明、共享提示及小样上下文共同变化，不归因单一改动。

第四次仅R30、两份材料、12785字符，复用`trade_prices.price`及Decimal给精确残差，不输入“舍入已证实”或目标状态；46.187秒，error=null。其余原件来源缺口保留。Python AST、git apply检查通过；未执行c1.decide后续证据应用/持久化检查，不宣称完整审核通过。

第四次实际`review_issue=complex_reasoning`仍不正确：缺完整单价精度、舍入依据及成交口径属于`missing_evidence`，更强模型不能补出来源。现已在R30通用说明补充沿既有协议区分这两类原因，不增加代码后判；该最后补充仅静态核查，未付费实调，不宣称路由已验证修复。子项除法精度表述问题也保留，不改写原始输出。

第四次有1次`rag_search`（running/completed两条事件）及2条模型用量trace。原始SSE的`assistant_result.source_lookup_gap`报告查询“报关单与发票单价一致性核对、单位换算及显示精度”后0条可用片段，4条候选因解析质量门禁被隐藏，未取得内部口径依据。SSE未展开工具返回正文，这一查询结果按模型返回记录，不冒称独立复核了检索后台；标准化结果的`external_sources={}`且`evidence_reads=[]`，不等于没有调用检索。

私有原始请求、SSE、全量结果和用量：`E:/HBCN_QA/business-badcase-20261104-01a1a0ed/{currency-amount,other-four,recheck-three,r30-final}/`。计算事实为同目录`r30-exact-calculation.private.json`。原件QA预期与本轮SDK输出分开，T/T标签来源另见`E:/2026_AgentStudy/Private_QA/parse-01a1a0f4/run14-badcase-independent-20261104-v1/pi-tt-source-extract.private.json`。

6条trace返回量累计input=1050175、output=8632、reasoning=21186、cache.read=79360；保留SDK原字段，不冒称唯一出口次数或实际账单。SDK cost_usd=0不代表免费，租户账单未知。首轮约95万input是实际大输入，后续已缩小，本轮不再扩展优化或增加调用。
