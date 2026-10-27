# AI 模块架构

> 2026-10-26 纠偏：当前目标遵循 [全链路 AI 自主初判共识](../integration/全链路AI自主初判共识-20261026.md)。本轮仅核对源码并修改文档；没有运行模型、OCR 或网站。以下现有聊天能力、待接入结构化能力和历史验收分别说明。

## 0. AI 执行内核与业务落表

AI 模块提供现有 OpenCode SDK 执行内核，不只是一条聊天旁路。解析中的语义抽取、候选消歧、字段兜底和 C1 中的 LLM 初判应复用该内核；不再手写一套 Agent 决定“模型能不能分析”。固定字段表、规则目录和结果 schema 由业务提供，AI 根据原文自主分析，输出工作值或逐规则初判及简短提醒，服务端做技术完整性校验后直接持久化。核实状态不等于值，人工审批不等于 AI 初判。

```mermaid
flowchart TD
  P[固定字段表与原件上下文] --> PA[解析语义适配：待接入]
  P --> CODE[确定性映射与计算]
  PA --> EX[AI模块现有OpenCode SDK执行内核]
  EX --> FV[字段工作值、来源、核实状态、提醒]
  CODE --> FV
  FV --> C1[C1：全部业务规则和材料上下文]
  C1 --> J[Jev]
  J -->|有效p不大于0.1或不小于0.9| JD[Jev初判]
  J -->|中间概率或失败、无概率| AD[C1结构化LLM适配：待接入]
  AD --> EX
  EX --> RD[逐规则status、confidence、reason、reminder、证据]
  JD --> SAVE[服务端校验schema、任务版本、权限后直接落表]
  RD --> SAVE
  SAVE --> REPORT[含未决初审报告与人工提醒]
  REPORT --> HUMAN[查改、补件、例外、外部核验及最终审批]
```

图为目标接线，不是已验收调用链。C1 保留主编排、Jev 保留第一判断；中间概率和 Jev HTTP 400、超时、坏 JSON、无概率均进入 LLM，不能直接形成 `unknown`。LLM 初判不以 Jev 同向投票、新增语义验真层或 GLM 批准为落表条件。真实证据不足可输出有具体原因的 `needs_review`，提醒可与 `pass/fail` 同时存在。局部失败只影响该字段/规则，不阻断其余条目和初审报告。

### 当前源码与目标之间的实际差距

| 接缝 | 本轮源码核对结果 | 待修改方向 |
|---|---|---|
| Python SDK / V1 | `AssistantClient` 提供会话、runs、事件、恢复；最终对象是 `message.content/citations/steps` | 保持聊天兼容；固定字段/逐规则结果需增加结构化调用适配，不能把现有聊天文本当已实现的业务 DTO |
| 内部执行协议 | `assistant_execution.execute_events` 调用 runtime `/runs`；协议 2 输入为 message、instructions、conversation、evidence，返回 `assistant_result.answer` | 复用执行内核并提供明确的结构化任务模式；不新增通用 Agent 框架 |
| runtime 角色 | `src/index.ts` 当前 `loan-review-assistant` 提示词为只读解释，不得批准、拒绝或改变贷款审核结论 | 保留禁止最终审批；结构化任务允许 AI 初判，避免把“不能审批”扩成“不能给业务初判” |
| 旧业务适配 | `business_review/llm.py` 已引用公共执行层，但仅指定语义项，且存在 semantic_refs、usable、引用全集、块数/长度等提前返回 | 由业务模块改为全量 C1 上下文；支持分批，移除替 AI 作业务判断的门槛，不要求每个输入都被引用 |
| C1 当前支路 | `business_review/c1.py` 的 `decide()` 仍经自身 client 调用；不能因旧 llm.py 引用了公共层便宣称 C1 已接 SDK | C1 保留路由与审计，LLM 通过共享执行适配接入并联测 |
| 证据预算 | runtime/assistant_evidence 当前有 20 条、单条 4,000 字截断行为 | 分批或受控按需取证，记录覆盖范围；不能静默丢规则/材料后称全量审核 |

结构校验只负责字段/规则 ID、JSON 类型、任务归属、引用真实性、版本与权限。缺 BBox、候选冲突、尚未人工核实、RAG 无结果等是输入和提醒，不能成为 AI 调用前的业务关卡。引用 ID 归属校验和 RAG 来源授权继续保留；它们不证明结论语义正确，也不替代模型分析。

业务落表由授权服务端适配执行；不授予聊天模型任意 SQL、文件写入或最终审批工具，也不把 AI 写入记录伪装成人工已核实。现有聊天入口仍只讨论和解释；自动主流程不要求用户手动创建会话、提问或逐条批准后才能落表。

## 1. 一张图理解边界

```mermaid
flowchart TB
  UI[慧眼 React 页面<br/>Ant Design X 聊天 / 轨迹]
  WF[同学的业务 workflow<br/>保留业务编排与审核状态]
  SDK[Python AssistantClient / HTTP V1]
  subgraph AI[AI 模块 · 主站 FastAPI 内]
    API[V1 边界<br/>审核 JWT / 任务 / 成员校验]
    RUN[持久运行<br/>幂等 / 事件 / 恢复 / 取消]
    CHAT[会话适配<br/>授权材料 / 历史 / Skill]
    EXEC[公共执行适配<br/>协议 / 预算 / 最终答案校验]
    EV[证据编号与引用归属]
    SK[Skill 仓库<br/>内置只读 / 私人增删改]
    CO[专家目录与成员管理]
    DB[(助手自有数据表)]
    API --> RUN --> CHAT --> EXEC
    CHAT --> SK
    API --> CO
    RUN --> DB
    SK --> DB
    CO --> DB
    EXEC --> EV
  end
  STRUCT[旧业务语义适配已引用公共层<br/>全量C1结构化接线待改] --> EXEC
  RT[独立 OpenCode runtime<br/>SDK / 工具白名单 / 最终答案提取]
  HSBC[汇丰模型 API<br/>仅服务端持有凭证]
  RAG[独立 RAG<br/>索引 / 检索 / 缺口]
  UI --> API
  WF --> SDK --> API
  EXEC --> RT --> HSBC
  EXEC -->|助手知识适配 / business_rules| RAG
```

| 能力 | 边界 |
|---|---|
| 对外封装 | V1 + Python SDK 已存在；新能力只做兼容扩展，同学不依赖助手内部文件 |
| Skill 仓库 | 本轮增加私人提示技能 CRUD；内置技能随版本发布，不运行用户代码 |
| 专家协作 | 真实审核账号及自填介绍；邀请后同一会话讨论、问 AI，不授予审批权 |
| 用户入口 | 历史目录失败与空历史区分并可原地重试；输入沿用 Ant Design X Sender 的 Enter / Shift+Enter / IME 语义；流式输出尊重用户手动阅读位置；手机高度按动态视口减顶栏约束，并验收到 360×640 |
| RAG | 助手适配已接，真实联合验收仍待完成；不接管 RAG 内部 |
| 结构化调用 | 旧 `business_review/llm.py` 已引用公共层；固定字段落表和全量 C1 SDK 接线尚待实现/验收，不由聊天测试担保 |
| 后续能力 | 独立机器身份、Agent 按需检索与统一法宝迁移仍属后续 |

## 2. 一次问答的时序

```mermaid
sequenceDiagram
  actor U as 审核人员 / 获准调用方
  participant API as 助手 V1
  participant DB as 助手存储
  participant C as 会话适配
  participant X as 公共执行层
  participant R as 独立 RAG
  participant O as OpenCode / 汇丰模型
  U->>API: 问题 + skill_id（可选）+ 幂等标识
  API->>API: 身份、任务、成员和技能归属校验
  API->>DB: 准入并持久化 run
  API-->>U: 202 / run_id
  API->>C: 执行会话问答
  C->>X: 授权上下文、技能指引、有限历史
  X->>O: 鉴权就绪检查
  opt 配置了知识库
    X->>R: 业务知识检索
    R-->>X: 原文片段 / 来源 / 缺口
  end
  X->>X: 证据预算与本轮 E 编号
  X->>O: 受控问题、指引与证据
  O-->>X: 公开工具进度、最终答复
  X->>X: 内部分析拦截 / 引用归属校验
  X-->>API: 答复 / 引用 / 限制
  API->>DB: 最终消息和终态原子提交
  U->>API: 按 cursor 读事件或恢复结果
  API-->>U: 公开执行摘要 + 最终消息
```

切换会话或任务时若有未发送草稿，先显式确认并隔离上下文：

```mermaid
sequenceDiagram
  actor R as 审核人员
  participant UI as 慧眼助手
  R->>UI: 选择另一个任务 / 历史会话 / 新建会话
  opt 当前有未发送草稿
    UI-->>R: 提示草稿将清空，避免问题串入另一任务
    alt 继续编辑
      R->>UI: 取消切换
      UI-->>R: 保留草稿和原上下文
    else 清空并切换
      R->>UI: 确认
      UI->>UI: 清空草稿，再切换上下文
    end
  end
```

正文在完整校验后按段展示；内部推理不返回。执行中公开步骤展开、完成后折叠。引用归属通过不等于法规适用性或审核结论已被证明。

### 已接纳运行断线恢复

```mermaid
sequenceDiagram
  participant UI as 慧眼页面
  participant API as 助手 API
  participant DB as 持久运行 / 会话
  UI->>API: 准入运行
  API->>DB: 保存 run 与消息
  API-->>UI: run_started
  UI->>API: 读取公开事件
  API--x UI: 浏览器连接中断
  API->>DB: 后台执行并提交最终消息
  UI->>API: 自动刷新会话
  API->>DB: 读取最终消息与运行终态
  API-->>UI: 权威最终答复
  UI-->>UI: 移除过期连接错误，不重新提交
```

只有确认同一 `run_id` 已持久完成才清除连接错误；恢复请求不创建新 run，防止审核人把传输失败误认为执行失败后重复提交。

### 历史同步与权限变化

```mermaid
stateDiagram-v2
  [*] --> 正常会话
  正常会话 --> 可重试同步异常: 网络错误 / 服务错误
  可重试同步异常 --> 正常会话: 拉取成功，保留并更新历史
  正常会话 --> 权限已变更: 目录移除或会话 403 / 404
  权限已变更 --> 正常会话: 用户重试且服务端重新授权
  权限已变更 --> 其他上下文: 用户明确切换
  权限已变更 --> 登录过期: 401
```

短暂同步故障保留已加载内容并显示重试入口；服务端明确拒绝后清除受保护消息、停止事件轮询并锁定发送，避免旧草稿意外变成新会话问题。新历史或任务切换仍经过原有草稿确认。

### 引用回到任务原件

```mermaid
sequenceDiagram
  participant X as 助手执行层
  participant API as 助手适配层
  participant UI as 慧眼页面
  participant PDF as 现有原件查看器
  participant FILE as 已授权原件接口 / 样本 PDF
  X-->>API: 本轮已验证引用（类型、来源编号、页码）
  API->>API: 仅匹配当前任务单据并校验路径与文件存在
  API-->>UI: 单据引用元数据（不加入模型证据）
  UI-->>UI: 仅任务单据显示“查看原件”
  UI->>PDF: 单据编号、文件、命中页
  PDF->>FILE: 带登录凭证读取原件
  FILE-->>PDF: 授权原件内容
  PDF-->>UI: 打开对应页供人工核对
```

RAG 引用保留知识来源与页码，但不映射为任务 PDF；缺失文件或不安全路径不显示原件按钮。上传件仍由现有权限接口裁定能否读取。

## 3. Skill 与上下文

```mermaid
flowchart LR
  LIB[技能库<br/>搜索 / 详情 / 新增 / 编辑] --> PICK[选中技能<br/>不自动发送 / 不覆盖草稿]
  PICK --> Q[用户输入问题<br/>或填入建议问题]
  TASK[可选关联任务<br/>仅获准材料] --> SEND[点击发送]
  Q --> SEND
  SEND --> CHECK[服务端读取本人技能<br/>应用固定安全边界]
  CHECK --> MODEL[本轮问 AI]
  DISC[发给成员] --> MSG[仅保存讨论<br/>不执行技能或模型]
```

| 数据 | 谁能改 | 生命周期 |
|---|---|---|
| 内置 SKILL.md | 项目维护者随代码发布 | 只读、版本与来源可查 |
| 私人技能 | 本人审核账号 | 创建 → revision 编辑 → 确认删除；并发旧版本拒绝 |
| 我的收藏 | 本人 | 加入 / 移除；不等于安装程序 |
| 任务材料 | 原业务模块 | 技能无法扩大访问范围或改审批状态 |

保存中的技能表单冻结输入与关闭操作，同一面板仅接受一个写请求；编辑或切换技能时清空旧导出预览，避免把旧版本当作新内容。

## 4. 专家加入同一会话

```mermaid
sequenceDiagram
  actor R as 创建审核人员
  participant D as 专家库
  participant API as 会话权限边界
  actor E as 专家审核人员
  R->>D: 浏览、搜索专业方向与介绍
  D-->>R: 真实账号 / 本人维护标签
  R->>API: 在任务会话邀请并确认共享完整历史
  API->>API: 创建者、专家有效性及任务权限
  API-->>E: 历史 + 具名讨论 + AI 问答
  E->>API: 讨论（不调用模型）/ 问 AI
  R->>API: 撤销
  API-->>E: 后续历史、事件、运行访问拒绝
```

无会话也能看专家库；先关联任务并开始会话才能邀请。标签匹配只是搜索建议，不伪称 AI 验证了专家资历。单会话同时一个 AI 运行；撤销权限不可能收回对方已经阅读的信息。

手机端（390×844）协作入口采用全宽专家抽屉；搜索、完整历史共享确认和成员列表均在抽屉内完成。邀请必须由创建审核人员确认，确认弹窗同时说明共享范围、任务权限和不授予审批权；S18 用真实 Edge fixture 检查抽屉 / 弹窗边界和无横向溢出。

## 5. 改哪里

| 改动目的 | 助手文件入口 |
|---|---|
| 稳定接口 / DTO | assistant_contract.py、assistant_schemas.py、routers/assistant*.py |
| 会话 / 业务上下文 | assistant_service.py |
| 共用模型执行 | assistant_execution.py、assistant_evidence.py |
| 知识接线 | assistant_knowledge.py（不改 rag_service.py） |
| Skill 数据与 API | assistant_skills.py、assistant_models.py、routers/assistant_skills.py |
| 多人运行 / 权限 | assistant_collaboration.py、routers/assistant_collaboration.py |
| React 交互 | AssistantView.tsx、SkillPanel.tsx、CollaborationPanel.tsx |
| OpenCode 封装 | code/assistant-runtime/src/；SDK 客户端在 code/assistant-sdk/ |

现有 V1 保持兼容；结构化适配的实施见 [当前规划](持续优化实施规划.md)。本轮不改代码或迁移业务状态。新增助手表须执行助手 Alembic 迁移；业务工作值/初判写入由业务服务负责。当前单 API worker；真实 RAG、正式比赛环境与跨模块业务节点另行联验，不把本机测试当作已上线。
