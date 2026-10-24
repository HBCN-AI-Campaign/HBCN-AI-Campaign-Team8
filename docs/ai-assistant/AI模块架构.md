# AI 模块架构

> 2026-10-23 · 分享入口。实线表示本轮实现，验收范围见 [测试集](核心测试集.md)；开发跟随 [实施规划](持续优化实施规划.md)。业务流程主控仍在业务组，慧眼只是 AI 能力的一种入口。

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
  STRUCT[业务结构化研判适配<br/>由业务组校验 DTO / 规则结果] --> EXEC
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
| 结构化调用 | 业务组已有适配引用公共执行层；其 DTO / 业务准确率由业务组验收，不由聊天测试担保 |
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

现有 V1 保持兼容；不做 Git 合并或业务流程迁移。新增表只属助手，部署须显式执行助手 Alembic 迁移。当前单 API worker；真实 RAG、正式比赛环境与跨模块业务节点另行联验，不把本机测试当作已上线。
