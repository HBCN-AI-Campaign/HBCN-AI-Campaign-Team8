# CloudCode → Codex 架构师交接（2026-10-25）

> 交接方：Claude Code「架构师」会话（本会话）。接收方：Codex 架构师。
> 本文件**不含任何密钥**；所有"通过"的表述均标明证据等级，**局部测试通过不等于全流程通过**。
> 本地 `lfc` 领先云端 `origin/lfc` **118** 个提交，**全部未推送**（引用前请重新数一次：`git rev-list --count origin/lfc..lfc`）。

---

## 一、各会话负责什么、工作目录、分支、最新提交

| 会话 | 负责 | 工作目录 | 分支 | 最新提交（交接时点） |
|---|---|---|---|---|
| 架构师（本会话） | 分支/口径/派工 | 主干 `E:\2026_AgentStudy\HBCN-AI-Campaign-Team8` | `lfc` | `d8060c0` |
| 解析模块 | `app/parsing`、OCR/多模态、回执缓存 | `.codex/worktrees/team8-lfc-modules/parser` | `lfc-parser` | `f0bc58b`（**会话已消失，产物在**） |
| 规则口径模块 | `app/rule_engine`、规则覆盖审计 | `.codex/worktrees/team8-lfc-modules/rule-gate` | `lfc-rule-gate` | `83c770b` |
| 业务审核模块 | `app/business_review`、人工核实层、走查 | **主干**（在 `lfc` 上直接提交） | `lfc` | `d8060c0` |
| 验收模块 | 回归基线、合并验证、端到端走通 | **主干** | `lfc` | `d8060c0` |
| 前端UI模块 | `code/frontend` 展示 | `.codex/worktrees/team8-lfc-modules/ui-align` | `lfc-ui` | `9a87e8f` |
| AI 助手模块 | 助手（`AssistantView` + `assistant_*` + `assistant-runtime`） | **主干**（只读盘点） | `lfc` | — |
| RAG 模块 | 检索链路 + `rag-service` | `.codex/worktrees/team8-lfc-modules/rag` | `lfc-rag` | `67494db` |
| 门禁修复与进度观测 | 只读观测（分支/工位图） | 主干 | — | 产出 `_branch_map-20261025.html`（未跟踪） |
| JEV 决策模型 API 中转渠道 | **用户本人的线**，非本架构师调度 | — | — | — |

**注意**：`业务审核模块`／`验收模块`／`AI 助手模块` 实际在**主干**上干活，**不在**各自命名的分支上（`lfc-test`/`lfc-business-review` 两条分支是历史残留）。

---

## 二、哪些成果已进 `lfc`、哪些尚未进

**已进 `lfc`（本日主要几笔）**
- `792be57` 解析增量 + 借款人兜底链（`lfc-parser → lfc`）
- `bdeca2c` 合入 `origin/main`（罗简线）：取**规则规格与材料**，**保留 lfc 运行骨架**
- `0c56710` 门禁修复：不再整体早退，**照跑全部规则**，未核实字段降为"未核验"
- `987e1d7` 门禁**精度修正** + 核实层接缝 + 判不了归因文档
- `e57c490` 修启动脚本 provider 类名（合并改名未跟上，**此前 8001 一重启即 ImportError**）
- `fe5c191` 模型口径测试修正 + 样本路径支持 `set_N/` 分组
- `7c7db20`/`02bb5bd`/`d8060c0` 等文档与点检标注
- **`23e493f` 报告导出搬入主干**（`business_review/report.py` + `cases.py` + 两个导出入口，按诚实口径适配）——**已进主干、但 8001 未重启故站点未验证**

**尚未进 `lfc`**
| 分支 | 独有提交 | 内容 |
|---|---:|---|
| `lfc-parser` | **7** | 内容寻址查重（`app/parsing/cache.py`）、`jobs.DATA_DIR` 可配、启动脚本守卫测试、必填字段订正清单、借款人来源标记 |
| `lfc-rule-gate` | **4** | `why` 区分两种阻断原因、`branch`/`lender_branch` 键名修复（**在办**） |
| `lfc-ui` | **7** | C1 候选收敛过渡补丁、D2/D7、`api.ts` 取消≠失败等（**部分内容已另在 `lfc` 上重复提交**） |
| `lfc-rag` | **5** | 检索/质量门禁/OCR 端点口径、模块交接文档 |
| `lfc-assistant` | **3** | 助手视图与验收脚本、模型口径修正 `ee711e2` |
| `lfc-test` / `lfc-business-review` / `lfc-preview` | 8 / 11 / 5 | **历史残留**，其中 `lfc-preview` 是 5179 那个演示线的源 |

---

## 三、未提交文件、未完成任务、已知问题

### 3.1 主干未提交（**交接时正在被会话编辑，未强行提交**）
已跟踪：
- `code/backend/app/config.py`、`code/backend/app/routers/tasks.py` —— **业务审核模块在办：报告导出搬移**
- `code/frontend/src/parsing/TaskFieldEvidencePanel.tsx`、`code/frontend/src/types.ts` —— **前端UI模块在办：冲突候选选定入口**
- `docs/business-review/实施规划与选型.md`
- `code/frontend/tsconfig.app.tsbuildinfo`（构建产物，**不建议提交**）

未跟踪（新文件）：
- `code/backend/app/business_review/report.py`、`code/backend/app/business_review/cases.py`、`code/backend/tests/test_business_review_report.py` —— **报告导出搬移的在办产物**
- `_branch_map-20261025.html`（只读观测图）
- `code/rag-service/machine-runtime/`

### 3.2 未完成任务（按用户"只盯一个交付"排序）
**唯一交付目标**：第 8 套**从真实页面导入 → 自动审核 → 明确指出问题 → 下载报告 + 补件邮件草稿**；**可以部分待核实，但不能只剩一屏待核实、也不能缺报告**。

1. **断点 1（第一步就断）**：页面**看不到"载入第 8 套材料"入口**。
   `GET /api/materials/sets` → `configured:false`、`available:false`，原因 **未配置材料根目录 `BUSINESS_MATERIALS_ROOT`**。用户在页面上**根本看不到这个入口**（不是点了报错）。
   根因：启动脚本 `code/backend/scripts/serve_business_review.py` 的 env 白名单**只有** `JWT_SECRET/ASSISTANT_RUNTIME_URL/ASSISTANT_RUNTIME_TOKEN`，**没带 `BUSINESS_MATERIALS_ROOT`**；`code/backend/.env` 里也没有。
   **正确取值已查实**：`E:\2026_AgentStudy\Python_code\HBCN_AI_Campaign_Team8_Clever\汇丰竞赛8组共享文件夹\01_汇丰业务文件\` 下有 `第八套材料（编造完）（客户&供应商名称更改）`（`material_sets.py` 按前缀 `第八套材料`/`第九套材料`/`第十套材料` 匹配，每套 7 份）。
   **另一条**：launcher 设的是 `BUSINESS_REVIEW_CASES_FILE`（cases.json），而页面读的是 `BUSINESS_MATERIALS_ROOT` —— **两套材料机制并存**，站点只配了前者。
2. **断点 2（最后一步必断）**：**没有报告下载 / 补件邮件草稿**。`8001/openapi.json` 全量扫过，**没有任何 report / mail / draft 端点**（**该结论的时点是 8001 启动时**，见下方更新）。
   **好消息**：**预览线 `lfc-preview` 上已有实现** —— `code/backend/app/business_review/report.py`（212 行，可打印 HTML，措辞已含"无法比较 / 未核验（待人工核实）"）+ `routers/tasks.py` 两个导出入口。**是"没搬过来"，不是"缺功能"**。
   **⚠️ 交接时点更新**：**业务审核模块已于交接过程中把报告渲染与两个导出入口搬入主干**（提交 **`23e493f`**，含 `business_review/report.py`、`cases.py`、`tests/test_business_review_report.py`）。
   **但两点必须写清**：① **8001 未重启**（用户要求不重启服务）→ **站点上该端点尚不存在、未验证**；② 前端"下载报告"入口**尚未接**（前端UI模块在办）。**所以这条不能算"已通过"，只算"已进主干、待重启后验证"。**
3. **"不能只剩一屏待核实"**：第 8 套授信函重解析后 **14 个字段 `accepted = 0`，其中 6 个是 `conflict`（多候选冲突）**。按项目口径**冲突候选不得当确认值** → **必须有人能在候选里选定并留痕**（前端入口在办），也可能要**收窄抽取范围**（45 页全文互相冲突）。

### 3.3 已知问题（尚未修）
- **`branch` / `lender_branch` 键名不一致**：`DRAWDOWN_VS_FACILITY_LETTER__BRANCH` 读 `dd.get("branch")`，而实际字段键是 `lender_branch` → **该规则永远无法真正比对提款分行**；今天显示 `not_applicable` 只是被"FOL 未核实"掩盖，**FOL 补齐后会立刻暴露**。已派规则线，含"规则字段键必须存在于字段 schema"的守卫。
- **`why` 一句话掩盖两种阻断原因**（"未核实" vs "已声明原件不存在"）——两者对用户下一步动作相反。
- **本机前端测试必然超时**：`code/frontend` 整套在本机 11–16 分钟、单例最长 105s，撞 60s 默认上限 → **假失败**。有效信号是 **CI**；本机要跑须**逐文件 + `--maxWorkers=1 --testTimeout=120000`** 并报单例耗时。
- **`origin/lfc` 顶点 `80dde95` 的 CI 是红的**（`Build frontend` 的一个历史 TS 类型错误），**当前本地分支不复现**（同命令本地通过）。
- **`code/backend/.env` 里三个 `AI_*` 是死配置**（全仓无引用），其中 `AI_MODEL=qwen3.8-flash` 与现行模型口径冲突；助手真正用的是 `code/assistant-runtime/.env`（实测 `deepseek-v4.1-flash`）。
- **RAG 侧**：主树代码 `POLICY_VERSION=v1` 且额外要求 approve，而验收数据是 `v3` → **读屏障把证据全滤掉、返回 200 + 空结果（静默失效）**，运维易误判成"库里没资料"。
- **助手侧（AI 助手模块回报补充）**：
  - **助手 CI 在 `lfc` 上仍是红的**，失败步骤 `Build frontend`（最近两次 run `40106428477`/`40070577044`）→ **供 Codex 认领**（本架构师侧已由验收模块从日志定性：一个历史提交的前端 TS 类型错误，**当前分支不复现**）。
  - `code/frontend/src/components/PdfSourceViewer.tsx` 是**跨模块共用文件**（被业务审核线 `80dde95` 改过）→ **这是 `lfc-assistant` 合并时的 2 个冲突文件之一**（另一个是 `docs/ai-assistant/README.md`）。
  - `docs/PROJECT_MASTER.md:340` 仍写"RAG 通过 `rag_service.RAGClient` 调用"，**与实测不符**（该 `RAGClient` 无生产调用方），**未授权未改**。
  - 助手侧**未提交残留为 0**；唯一非 Git 写入是 `.claude/launch.json` 增加的 `assistant-check-5183`（保留）。
  - **8090 runtime 由助手线起，PID 41776**，`/readyz` 200、`/runs` 真实模型答复；**RAG 线复用中，按收尾要求不停。**

---

## 四、当前网站地址、端口、启动目录、对应分支版本

| 站点/服务 | 端口 | 前端/后端 | 启动目录 | 对应分支/版本 | 说明 |
|---|---|---|---|---|---|
| **主干站（用户在看、演示用）** | **5173** | 前端 vite dev | `code/frontend` | `lfc`（工作区） | `code/frontend/.env.local` 里 `HBCN_API_TARGET=http://127.0.0.1:8001` |
| 主干后端 | **8001** | 后端 uvicorn | `code/backend` | `lfc` | 由 `scripts/serve_business_review.py` 启动，**PID 1240**（终端 tab `c3`），data-dir `%TEMP%/hbcn-uiview-20261025` |
| 预览线前端 | 5179 | 前端 | `cloud-business-review/code/frontend` | `lfc-preview` | **落后主干 140+ 提交、不含门禁修复**（用户此前一直看这个） |
| 预览线后端 | 8005 | 后端 | 同上 | `lfc-preview` | data-dir `%TEMP%/hbcn-cloud-br-20261024` |
| 助手 runtime | 8090 | Bun/OpenCode SDK | `code/assistant-runtime` | — | `AI_MODEL=deepseek-v4.1-flash`；RAG 线在用 |
| 材料静态服务 | 8899 | 静态 | — | — | 验收模块记录"未重启、未停止、未占用" |
| 各会话预览实例 | 5181 / 5183 / 5185 | 前端 | 各会话工作树 | — | 属"别的会话占用的 5 个 dev server 位"，导致验收模块**开不了 5173**（`preview_start` 报上限 5） |

**启动命令（主干 8001，实测可用）**
```
& 'E:\2026_AgentStudy\HBCN-AI-Campaign-Team8\code\backend\.venv\Scripts\python.exe' 'scripts\serve_business_review.py' --team-root 'E:/2026_AgentStudy/HBCN-AI-Campaign-Team8' --data-dir 'C:/Users/28462/AppData/Local/Temp/hbcn-uiview-20261025' --port 8001
```
**必须用 `code/backend/.venv` 的 python**：系统 Python312 **没有 `paramiko`**（而 `requirements.txt` 里**也没写** `paramiko`，属部署缺口）；launcher 要用它建 OCR SSH 隧道。
**8001 现在的代码时点**：启动于 HEAD `7388e79`；其后 HEAD 前进到 `d8060c0`，但中间两笔是**纯文档提交**，故**行为等价**。

---

## 五、第 8 套实际测到哪一步 + 证据 + OCR 缓存位置

### 5.1 测到哪一步（`2026-0004`，站点数据路径）
- **规则确实跑起来了**：36 条 finding = **34 条业务规则** + 2 条门禁 WARN（`PARSING_READY`、`FACILITY_APPLICABILITY`）。
- **分布（精度修正后）**：clean 副本 **真实结论 8（5 pass + 3 fail）· 因字段 15 · 专项未实现 4 · 自身告警 4 · 不适用 3**；**站点上 pass 为 4**（少 1 条，因该任务上有一条**验收写入的终态** `PAYMENT_INSTRUCTION-01.amount_in_words` → 该规则正确降为 warn）。
- **逐条翻转（修正前 → 后）**：**7 条**（6 升 1 降）：`DRAWDOWN_VS_PAYMENT__AMOUNT` warn→fail、`SUPPORTING__CONTRACT_NO` warn→fail、`DRAWDOWN__PAYMENT_ACCOUNT`/`SUPPORTING__BILL_OF_LADING_NO`/`SUPPORTING__QUANTITY`/`SUPPORTING__SELLER` warn→pass、`PAYMENT__AMOUNT_IN_WORDS` pass→warn。
- **闭环走到**：页面**无法导入第 8 套**（断点 1）→ 因此**从未在浏览器里完整走完**；规则侧到"重跑核对并落库"为止；**报告导出不存在**（断点 2）。
- **端到端走通者的原话**：本轮走的是**页面所调用的同一条数据路径**（HTTP API on 8001），**不是浏览器里的真实点击**（其会话的浏览器预览槽位被别的会话占满，5/5，无法开页面）。

### 5.2 FOL 重解析结果（关掉"识别被截断"那件事）
产物：`C:/Users/28462/AppData/Local/Temp/hbcn-reparse-20261025/`
- `fol-reparse-summary.json` —— 45 页、**1402.3 秒**、`issue_codes: []`、**`truncated: []`**（**截断已消除**）、`mapping_calls 15 / vision_calls 15`；
- **但 `accepted: 0`**、`unresolved_required` 仍为 `[borrower, facility, facility_amount, allowed_currencies]`；状态：`conflict` 6 / `needs_review` 7 / `missing` 1。
- `fol-reparse-document.json`、`reparse.log`、`reparse_aborted-1.log`、`reparse_fol.py`、`run_reparse.cmd`。
- **结论**：**重解析清掉了页面级错误，但没有产出可采信字段** → "因字段"那一桶**不会因此下降**。**且它是在解析模块自己的工作树里跑的，站点上的 FOL 回执未变。**

### 5.3 证据与 OCR 缓存位置
- **站点侧解析回执**：`code/backend/parser_data/runs/*.json`（含真实材料识别结果；**已在 `code/.gitignore:14` 忽略，`git ls-files` 为 0**）
- **解析模块工作树回执**：`.codex/worktrees/team8-lfc-modules/parser/code/backend/parser_data/runs/`
- **内容寻址缓存**：`PARSER_RESULT_CACHE_DIR`（默认同级 `cache/`）；键＝`文件 sha256 + OCR provider + 视觉模型名 + schema 版本`；**带错误回执不落缓存**（`ae54325`）
- **站点验收数据目录**：`%TEMP%/hbcn-uiview-20261025`（`acceptance.db`、`cases.json`）
- **回归基线文档**：`docs/integration/回归基线-20261025.md`（R4→R6，含"合并带出的 7 处缺陷"一览与三条教训）
- **第 8 套判不了归因与杠杆排序**：`docs/business-review/第8套判不了归因与杠杆排序-20261025.md`
- **规则覆盖审计 / id 分叉对照 / 原件无字段处置口径资料核查**：均在 `docs/business-review/`

---

## 五之二、判定层定案（**用户 2026-10-25 拍定**，由「JEV 决策模型 API 中转渠道」会话转达）

> 本节是**用户拍定的架构决策**，非本架构师判断。下列成绩为**该会话自报的实测**，本交接未独立复核；引述时请连同其自述的局限一起读。

**C1 五步判定**：
1. **代码规则**算死**数值/编号/日期/账号/位数/存在性**；
2. **Jev 1.14** 判语义项：**p ≥ 0.90 判"成立"、p ≤ 0.10 判"不成立"**，两端**直接采纳**；
3. `0.10 < p < 0.90` 交 **`deepseek-v4.1-flash`** 复判，**与 Jev 同向即采纳**；
4. 仍分歧交 **`glm-5.3`**（**输出预算须 ≥ 4000 tokens**）；
5. **答不出才转人工**。

**必须 fan-out**：**同一份材料的所有问题合并成一次请求**。该会话实测：10 问一次 **0.95s** vs 逐个 **11.29s**（快 12 倍、省约 7 倍 token）；16 问时准确率不掉（16/16）。②③ 可并行。

**该会话自报成绩**：真实材料（第 8/9/10 套，**49 条**）**100% 准确、0 漏检、0 误报、0 转人工**、单套 **0.19 秒**、模型成本约 **3 厘钱**。

**⚠️ 已知风险（执行时必须二选一）**：第 ④ 步 `glm-5.3` **会"答得出但答错"**（合成集 T5-14 上给错结论，使 C1 掉到 **98.7%**）。**要么** ④ 的结论**仍回人工确认**，**要么** ④ **直接转人工、不调 glm（即 C4 方案，真实材料上同样 100%）**。**Codex 落地时必须明确选哪个。**

**答辩可用的三条实测**（该会话提供）：① 纯 deepseek 全判在合成集 **93.4%**（1 漏检 4 误报），且概率只有 0/1、**系统无法分流**；② **Jev 在真实材料上单独用只有 89.8%**——**不配门槛或规则层不及格**；③ 换旗舰 `glm-5.3` 全判能到 100%，但每题 **7.7 秒**、每批约 **¥1.5**，**概率仍是 0/1**。

**权威文档**：`docs/business-review/架构选型报告-最终版-20261025.md`（开头"选型结论"节含完整实施规格）、`判定能力对照测试报告-20261025.md`、`真实材料判定测试集-第8-10套.json`；脚本与逐条结果在共享资料夹 `04infra资源/05a~05q`。

**该会话自述的遗留**：真实材料测试集**目前只有 6 条语义题**（生成器只生成"能用代码算答案"的规则），**语义层与 0.90/0.10 阈值定标尚未被充分验证**，建议下一轮补语义/复合/缺件题。

---

## 六、正在运行且尚未结束的任务

| 项 | 状态 |
|---|---|
| 8001（主干后端，PID 1240）/ 8005（预览线后端）/ 5173 / 5179 / 8090（助手 runtime） | **均在运行，按用户要求保持现状**（不重启、不停止） |
| FOL 45 页重解析 | **已结束**（1402.3 秒，14:38 DONE），产物见 §5.2 |
| **跨会话消息** | **被平台限流暂停**（"已发 10 条/用户未再输入"）→ 收尾通知只发出了 3 条（业务审核模块／验收模块／规则口径模块）；**前端UI模块、AI 助手模块、RAG 模块、观测会话未收到**，请 Codex 或用户代为转达下方"给各会话的收尾要求" |
| 业务审核模块 | 在办：**报告导出搬移**（未提交，见 §3.1） |
| 前端UI模块 | 在办：**冲突候选选定入口**（未提交，见 §3.1） |
| 规则口径模块 | 在办：`why` 拆分 + 键名修复（未提交，在 `lfc-rule-gate`） |

### 各会话收尾回报状态
- **已收到完整五项回报**：**验收模块**（要点已并入本文件：无未提交残留、无运行中任务、服务一律未动、两个断点原样保留）。
- **收尾通知已送达**：业务审核模块、验收模块、规则口径模块、**AI 助手模块**。
- **收尾通知未送达**：**前端UI模块**（跨会话消息被平台限流：11 条/用户未输入）、**RAG 模块**与**观测会话**（其 inbox 已失效，会话可能已结束）→ **请 Codex 或用户代为转达 §六 的"给各会话的收尾要求"**。
- 其余会话的状态取自它们**此前的常规回报**（已并入 §1–§3）。**判定层定案**来自 JEV 线（见 §五之二）。

### 给各会话的收尾要求（请代为转达上述未收到的会话）
1. **停止领取新任务**；手头一件做到自然终点。
2. 正在跑的 OCR/模型/测试**让本轮自然结束、保存结果，不重复调用**（**不要重跑 OCR**）。
3. **已完成且验证过的**按功能提交到**当前分支**，**只暂存明确文件、不 `git add .`**；**未完成的保留并列清楚，不强行提交**。
4. **不合并分支、不推送、不删除分支、不重启或停止任何现有网站服务**。
5. 回报五项：会话/目录/分支/最新提交；已进 `lfc` vs 未进；未提交文件与未完成任务；已知问题；运行中未结束的任务。
6. **不复制密钥；不把局部测试通过写成全流程通过。**

---

## 七、给 Codex 的入口建议（不属于本架构师的执行范围）
1. **先修断点 1**（让页面能导入第 8 套）：给 launcher 的 env 白名单加 `BUSINESS_MATERIALS_ROOT`，值取 `…\汇丰竞赛8组共享文件夹\01_汇丰业务文件\`（需重启 8001 生效）。
2. **再修断点 2**：`business_review/report.py` + 两个导出路由**已搬入主干（`23e493f`）**；**重启 8001 后先验端点是否存在**，再让前端UI模块接"下载报告"入口，并按诚实口径（结论先行、带未决计数与审核版本、写明"不得视为通过"）核对导出物。
3. **然后才是"不能只剩一屏待核实"**：冲突候选的选定入口 + 抽取范围是否收窄。
4. **唯一版本/唯一材料/唯一页面**：`lfc` HEAD（每轮重数）/ 第 8 套 / `127.0.0.1:5173`，**从页面导入开始走到能下载报告**，逐轮报断点与归属。
5. **`main` 保持不动。**