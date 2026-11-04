# AI 模块架构

> 2026-10-28 状态同步：本地 `lfc@0ec542b` 已保留 `4218493` 的 MCP/审核自主检索及内部字段/规则接线。本文当前实现段已更新，历史问答/浏览器证据仍限原轮次；本次仅文档核对，未运行服务或模型。证据分级与未解决项见 [模块入口](README.md)。

## 0. AI 执行内核与业务落表

AI 模块提供现有 OpenCode SDK 执行内核，不只是一条聊天旁路。解析中的语义抽取、候选消歧、字段兜底和 C1 中的 LLM 初判应复用该内核；不再手写一套 Agent 决定“模型能不能分析”。固定字段表、规则目录和结果 schema 由业务提供，AI 根据原文自主分析，输出工作值或逐规则初判及简短提醒，服务端做技术完整性校验后直接持久化。核实状态不等于值，人工审批不等于 AI 初判。

```mermaid
flowchart TD
  P[固定字段表与原件上下文] --> PA[解析resolve_parse_fields：已接入]
  P --> CODE[确定性映射与计算]
  PA --> EX[AI模块现有OpenCode SDK执行内核]
  EX --> FV[字段工作值、来源、核实状态、提醒]
  CODE --> FV
  FV --> C1[C1：全部业务规则和材料上下文]
  C1 --> J[Jev]
  J -->|有效p不大于0.1或不小于0.9| JD[Jev初判]
  J -->|中间概率或失败、无概率| AD[assistant_business：rule_review]
  AD --> EX
  EX --> RD[逐规则status、confidence、reason、reminder、证据]
  JD --> SAVE[服务端校验schema、任务版本、权限后直接落表]
  RD --> SAVE
  SAVE --> REPORT[含未决初审报告与人工提醒]
  REPORT --> HUMAN[查改、补件、例外、外部核验及最终审批]
```

图为当前源码接线，不代表完整真实流程已验收。C1 保留主编排、Jev 保留第一判断；中间概率和 Jev HTTP 400、超时、坏 JSON、无概率均进入 SDK LLM。LLM 初判不以 Jev 同向投票或 GLM 批准为条件；当前服务端仍检查原件引用及分组子规则完整性/一致性，不能将文档目标误写成这些校验已经删除。真实证据不足可输出有具体原因的 `needs_review`，独立项继续。

### 当前源码接线与剩余边界（2026-10-28）

| 接缝 | 当前源码事实 | 验证 / 限制 |
|---|---|---|
| Python SDK / V1 | `AssistantClient` 仍返回聊天消息；公开契约 1.3.0、SDK 1.1.2 | 没有公开字段/规则机器 API，不将内部协议当公开端点 |
| 内部结构化协议 | `assistant_business.run_business_analysis` → runtime `/runs`，协议 2、mode=business、operation=field_resolution/rule_review、business_payload；返回 structured.items 和 model_trace | 固定 ID、状态、金额类型等校验后由调用方持久化；不写任意业务库 |
| runtime 角色与工具 | 已有聊天及业务两个角色，共享授权证据、rag_search、法宝 search_article/get_article | 无 business 禁查或 inline 全禁工具；真实 search_article 有证据，RAG 仅夹具、get_article 未真实验收 |
| 解析与 C1 | pipeline.resolve_parse_fields 调 field_resolution；c1.decide 的中间/失败支路调 rule_review | 旧 llm.py 不能代表当前 C1 主路径；保留 Jev 两端路由，不是每条规则都调用 SDK |
| 业务输入交付 | business-mode 对 JSON 字符数 <=128000 的 payload 完整内联；更大输入每片16000字符，带 SHA/游标读取 | 内联/分片均允许检索；聊天 evidence 的预算不代表业务 payload 被同样截断；仍有总请求体等技术上限 |
| 视觉兜底 | Qwen3.8-flash 从真实页图提取，图像转录候选进入字段 SDK；DeepSeek runtime 只处理文本结构化 | 真实单页持久化验证完成；不伪造 OCR/BBox，不等于全案页面通过；详情见解析验收 |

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
  STRUCT[解析 / C1内部结构化适配<br/>assistant_business] --> RT
  RT[独立 OpenCode runtime<br/>SDK / 工具白名单 / 最终答案提取]
  HSBC[汇丰模型 API<br/>仅服务端持有凭证]
  RAG[独立 RAG<br/>索引 / 检索 / 缺口]
  UI --> API
  WF --> SDK --> API
  EXEC --> RT --> HSBC
  EXEC -->|助手知识适配 / business_rules| RAG
  RT -->|rag_search / business_rules| RAG
  RT -->|search_article / get_article| LAW[北大法宝MCP]
```

| 能力 | 边界 |
|---|---|
| 对外封装 | V1 + Python SDK 已存在；新能力只做兼容扩展，同学不依赖助手内部文件 |
| Skill 仓库 | 本轮增加私人提示技能 CRUD；内置技能随版本发布，不运行用户代码 |
| 专家协作 | 真实审核账号及自填介绍；邀请后同一会话讨论、问 AI，不授予审批权 |
| 用户入口 | 历史目录失败与空历史区分并可原地重试；输入沿用 Ant Design X Sender 的 Enter / Shift+Enter / IME 语义；流式输出尊重用户手动阅读位置；手机高度按动态视口减顶栏约束，并验收到 360×640 |
| RAG | 助手适配已接，真实联合验收仍待完成；不接管 RAG 内部 |
| 结构化调用 | 字段及 C1 的 SDK 适配已实现/合入；真实单页字段、隔离法规查询与全案业务验收分开记录 |
| 后续能力 | 独立机器身份、真实审核 RAG / get_article 联验及全案页面验收未完成；按需检索代码已交付 |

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
  participant FILE as 已授权真实原件接口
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
