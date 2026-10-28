# 第八套 benchmark 前端逐项核对

## 2026-10-28 当前合入状态补充

本文主体以 `ef62826` 与历史 `run45` 为核对对象，仍保留作旧快照和字段语义证据；它不是当前 lfc 的运行结果，也不是第8套最终业务真值。当前本地 `lfc@0ec542bb197ba546f7ee6b1b9f1258f8e8ac1b44` 已包含后续审核展示、字段来源/工作值分离、解析视觉兜底和版本接口改动。

- 当前 `BusinessReviewPanel` 从已有 `c1_review.service_error` 显示“AI执行失败”，对 `PARSING_READY` 显示“识别诊断”，并保留原始原因、四态业务状态和证据不足提示；不会通过规则文字猜测技术失败，也不会把 `needs_review` 改成 `fail`。
- 当前 `ParsingEvidencePanel` 区分工作值、建议值、候选原文、来源类别、模型自报置信度、核实状态和真实页码/BBox。自动采信或 `accepted` 仍是工作值/采信表达，不等同人工确认或最终规则通过；缺少有效坐标时继续显示“无法定位”，不造框。
- 解析视觉兜底修复 `ac8d61d` 已在当前 lfc 合入。本文的前端职责是如实显示保存的候选、来源和诊断，不把视觉读取结果升级为已核实，也不以 accepted 数量替代自动完成度。

### 当前证据分层

| 状态 | 说明 |
| --- | --- |
| 候选交付 | 本文记录的 run45 对照和前端离线组件回归（原记录 26 项）属于历史候选/静态核对。 |
| 已合入 | 当前合并提交包含审核面板 AI 技术失败标签、解析证据展示、字段编辑及视觉兜底相关改动；合并后前端 47 项定向测试和构建通过，但其中不含真实业务模型调用。 |
| 真实流程通过 | 第8套真实页面对旧 run 的恢复、建单、工作台和报告路径已通过；该证据固定在旧 API/Runtime 与 `aab6bda` 前端版本，不能写成当前合并 SHA 已重新完成 benchmark 或全案闭环。 |

run49 当前仍有 22 项待核实，其中 3 项来自同一 SDK JSON 失败，另外还有解析诊断和证据不足项；这些结论由业务审核和解析证据决定，前端仅负责分层呈现。E19 独立 finding、完整子规则映射及第9/10套真实材料仍未由前端补造或宣称通过。

前端模块基线 `ef62826`；只读核对集成树和本机留存 run45，未启动服务、浏览器或真实模型请求。修改仅在 dacc 前端模块树。

## 八项身份与 run45 对照

原始来源为私有 `C:/Users/28462/AppData/Local/Temp/hbcn-set8-direct-benchmark-20261026/benchmark.json` 的八条 rows；只读取，不复制业务原文进仓库。它是历史局部参考，不能当最终业务真值。仓库《第八套-独立AI复核结论》摘要漏 E60、重复讨论 E42，不能按其5+3列表当八条唯一规则。

| 原始 benchmark | Excel 参考格 | run45 finding / 状态 |
| --- | --- | --- |
| GOODS | E53 | SUPPORTING__GOODS_OR_SERVICE / needs_review |
| PURPOSE_COVERAGE | E57 | SUPPORTING__PURPOSE_COVERAGE / needs_review |
| FACILITY | E15 | DRAWDOWN_VS_FACILITY_LETTER__FACILITY / needs_review |
| CURRENCY | E17 | DRAWDOWN_VS_FACILITY_LETTER__CURRENCY / needs_review |
| FOL_PURPOSE | E34 | DRAWDOWN_VS_FACILITY_LETTER__PURPOSE / needs_review |
| GOODS_FOL_PURPOSE | E60 | SUPPORTING__GOODS_FOL_PURPOSE / needs_review |
| AMOUNT_REQUIRED | E19 | **缺少独立 finding**；不能拿金额/额度检查替代金额必填 |
| PAYMENT_COVERAGE | E42 | DRAWDOWN_VS_PAYMENT__AMOUNT / fail |

本表仅按规则语义关联历史参考与现有 finding，不等于子规则逐条已执行，更不将 benchmark 历史答案写入页面。缺少的 E19 需要业务规则/契约补齐，前端不制造结论。

## 已证实展示缺陷与改动

- run45有13项空evidence_refs但保留原规则evidence，旧空数组会遮蔽原证据（含E34/E60）。空引用现在显示原规则证据并明确标注“原规则记录，不代表 AI 已核验”，非空初判引用保持独立来源。

- 旧 `BusinessReviewPanel` 仅识别数组第四格或对象 `source` 中的定位。run45 用途覆盖的 `evidence_refs` 在顶层携带 page/BBox，旧实现将其丢失，因没有嵌套 source 而不提供原文入口。
- 新 `reviewEvidenceRows` 同时读取 flat/nested/旧数组格式；仅当前材料版本按唯一 doc_code 补单据目录的 pdf_file；历史版本缺路径时不借当前原件，保持本轮证据自带页码/BBox，不取实时 field_sources、不猜框、不改输入对象。匹配不唯一则不补路径。
- 每行明确展示单据、页码/BBox或“无法定位”；无坐标但有PDF仅允许查看原件并明确无法定位。无证据时直接说明本项未提供材料证据。PDF组件继续校验坐标并负责真实高亮。
- 显示审核批次及当前/历史材料版本，规则ID、findingID、来源层级；保留原状态、初判路径、C1原因、代码规则原始结果、人工提醒和AI参考的独立呈现。AI提醒不改变通过状态。
- TaskObjectView只传现有单据目录，未新增API/POST、修改后端、终审门禁或benchmark答案。

## 离线验证与限制

新增合成回归覆盖flat真实格式坐标保留、唯一原件匹配、nested兼容、非法/缺坐标不伪造、输入不突变；组件回归覆盖run45身份信息、提醒与状态独立、有效坐标回调、无坐标查看原件，以及七个现有finding不伪造第八项。另保留现有任务页和快照竞态回归。最后修改后证据/审核面板两文件18项通过；此前任务页/报告8项通过（该页仅增加单据目录传参，测试中面板为Mock）。共26项相关离线回归覆盖，不代表全量测试或真实页面验收。最终npm run build通过，仅保留既有大chunk提示。

未做真实页面验收。大量run45引用本身没有页码/BBox或原文摘录；前端只能显示已保存的字段引用及缺口，不能宣称这些规则已逐页核验。表内状态仅说明留存run45，与未来新run和benchmark真值不能混用。E19独立finding、完整规则来源/子规则映射及缺失原文定位仍需后端/业务提供；本补丁没有把86子规则压成八条判定或反向扩写。
