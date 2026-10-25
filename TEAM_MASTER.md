# Team 8 项目 Master

> 更新于 2026-10-24。本文保留六张统一的“建议优化”图：全组架构、分工时序、业务审核、文件解析、AI 助手、RAG；不再并列维护现状图。图表达统一目标结构，是否已实现以本文“当前验收状态”和各模块验收记录为准。实线表示模块职责/调用，虚线表示待接通或待验收。本次修改尚未提交到远端 `lfc`。

## 1. 团队分工

| 成员 | 负责内容 | 联系方式 |
|---|---|---|
| **诸葛** | **业务编排**、审核 Agent、答辩 | 26263050084@m.fudan.edu.cn |
| **吴杨** | 与诸葛共同推进审核 Agent，按实际时间参与 | yangwu26@m.fudan.edu.cn |
| **罗检** | 主站前后端、任务 API、确定性规则、共享接口集成 | 26263050030@m.fudan.edu.cn |
| **陈子业** | 与肖瑶共同负责文件解析/OCR、部署接线 | ziyechen26@m.fudan.edu.cn |
| **肖瑶** | 参与业务编排；与陈子业共同负责文件解析/OCR、部署接线 | 26263050060@m.fudan.edu.cn |
| **刘范聪** | AI 助手、OpenCode runtime、RAG | 26263050026@m.fudan.edu.cn |

**职责口径：**文件先解析，再由代码驱动规则和专项审核。低置信、缺定位或单项无法核验只影响相关检查，必须记录原因并继续其余流程；自动初审报告生成后，问题进入待复核队列，不把人工确认设为中间断点。

## 2. 全组架构与分工图（建议优化）

```mermaid
%%{init: {'theme':'base','themeVariables':{'darkMode':true,'background':'#0d1117','primaryColor':'#1e3a8a','primaryTextColor':'#e6edf3','primaryBorderColor':'#60a5fa','lineColor':'#8b949e','secondaryColor':'#1f2937','tertiaryColor':'#111827','clusterBkg':'#111827','clusterBorder':'#30363d','edgeLabelBackground':'#0d1117'}}}%%
flowchart TB
    U[经办人 / 审核人员]
    UI[主站 React 页面 / 审核工作台<br/>罗检]
    subgraph CASES[真实前端中的独立业务 Case]
        C8[第8套<br/>主体名称关系]
        C9[第9套<br/>合同与发票单价]
        C10[第10套<br/>合同编号关联]
    end
    KBUI[RAG 知识库工作台<br/>刘范聪]
    TASK[主站 FastAPI<br/>任务、权限、版本与结果 API<br/>罗检]
    PARSE[文件解析 / OCR<br/>陈子业 + 肖瑶]
    FACTS[字段事实<br/>原始值、规范值、页码、BBox、质量]
    subgraph AUDIT[业务审核 Agent：代码驱动工作流<br/>编排：诸葛、肖瑶；审核：诸葛、吴杨]
        HARD[第一层：确定性强规则<br/>规则引擎由罗检维护]
        DECISION[第二层：决策模型<br/>独立校准后才可用]
        LLM[第三层：大语言模型研判<br/>按需请求 AI 模块]
        FINDINGS[统一审核发现<br/>通过 / 差异 / 缺证 / 未核验]
        HARD -->|规则可确定| FINDINGS
        HARD -->|需要语义判断| DECISION
        DECISION -->|校准置信度达到 0.9| FINDINGS
        DECISION -->|低于阈值或不可用| LLM
        LLM --> FINDINGS
    end
    REPORT[自动初审报告 / 邮件草稿<br/>已核验项、差异、未决项与错误]
    NEXT[当前 Case 自动流程完成<br/>可立即切换下一 Case]
    HUMAN[异步待复核队列<br/>原因、证据、PDF 定位、处置留痕]
    FINAL[人工处置后更新结论与审计记录]
    subgraph AIM[AI 助手模块：刘范聪]
        AI[统一 AI API / 外层 Agent]
        SDK[OpenCode SDK runtime]
    end
    RAG[RAG 独立服务<br/>检索证据与独立知识问答]
    MCP[北大法宝 MCP<br/>AI 模块唯一适配]
    MODEL[汇丰获准模型 API]
    DB[(PostgreSQL + pgvector)]
    ORIG[(RAG 原件存储)]

    U --> UI
    UI --> C8 --> TASK
    UI --> C9 --> TASK
    UI --> C10 --> TASK
    U --> KBUI --> RAG
    TASK --> PARSE --> FACTS --> AUDIT
    FACTS -.缺字段、低置信、缺定位：只影响相关检查.-> FINDINGS
    AUDIT --> REPORT --> NEXT
    REPORT -.未决项异步进入复核，不阻断当前或其他 Case.-> HUMAN --> FINAL
    LLM <-->|结构化研判请求 / 结果| AI
    AI <--> SDK
    SDK <--> MODEL
    AI <-->|按需知识工具| RAG
    AI <-->|按需法规工具| MCP
    RAG <-->|索引与查询| DB
    RAG -.原件持久化路径待验收.-> ORIG
    RAG -.内部有限检索推理.-> SDK
```

第 8、9、10 套在真实前端分别作为独立 Case，材料、运行状态和报告互不混用。单项字段或规则无法核验时记录为未决并继续其他检查；自动初审报告生成后即可切换下一 Case，人工复核与终审在待办队列中继续，不作为中途确认门。

工作流负责决定下一步执行哪层；LLM 不决定强规则是否跳过。图上标注的 `0.9`（即 90%）必须是经独立数据校准的置信度，不接受模型自报分数；当前决策模型尚未校准。北大法宝 MCP 只由 AI 模块适配，不放在 RAG 内部。RAG 的有限检索推理与外层 AI 的通用任务规划是两种不同职责。

## 3. 全组分工时序图（建议优化）

```mermaid
%%{init: {'theme':'base','themeVariables':{'darkMode':true,'background':'#0d1117','primaryColor':'#1e3a8a','primaryTextColor':'#e6edf3','primaryBorderColor':'#60a5fa','lineColor':'#8b949e','secondaryColor':'#1f2937','tertiaryColor':'#111827','clusterBkg':'#111827','clusterBorder':'#30363d','edgeLabelBackground':'#0d1117','actorBkg':'#1e3a8a','actorBorder':'#60a5fa','actorTextColor':'#e6edf3','signalColor':'#8b949e','signalTextColor':'#e6edf3','labelBoxBkgColor':'#1e3a8a','labelBoxBorderColor':'#60a5fa','labelTextColor':'#e6edf3','loopTextColor':'#e6edf3','noteBkgColor':'#1f2937','noteTextColor':'#e6edf3'}}}%%
sequenceDiagram
    autonumber
    actor U as 经办人 / 审核人员
    participant W as 主站页面与任务 API（罗检）
    participant P as 文件解析 / OCR（陈子业、肖瑶）
    participant O as 业务编排 Workflow（诸葛、肖瑶）
    participant R as 确定性规则（罗检）
    participant A as 审核 Agent（诸葛、吴杨）
    participant AI as AI 模块 / SDK runtime（刘范聪）
    participant K as RAG
    participant M as 北大法宝 MCP
    participant H as 人工复核
    loop 首轮依次验收第 8、9、10 套；每套作为独立 Case
        U->>W: 打开 Case 并导入该套材料
        W->>P: 原件与任务版本
        P-->>W: 已识别字段、定位、质量告警和局部错误
        W->>O: 完整解析回执；未知字段保留为空
        O->>A: 自动启动代码驱动的审核流程
        A->>R: 第一层强规则核对
        R-->>A: 通过、差异或无法比较（附原因）
        opt 需要已校准的决策模型
            A->>A: 第二层决策模型评估
        end
        opt 需要语义研判
            A->>AI: 具体问题、现有事实和证据
            opt 需要知识依据
                AI->>K: 按需查询知识证据
                K-->>AI: 原文引用、位置或未命中说明
            end
            opt 需要法规外部核验
                AI->>M: 调用唯一法宝适配
                M-->>AI: 法规结果与来源或错误说明
            end
            AI-->>A: 有依据的意见、引用或未核验项
        end
        A-->>O: 汇总已核验项、差异、未决项和错误
        O-->>W: 生成自动初审结果与报告/邮件草稿
        W-->>U: Case 自动环节完成；可切换到下一套
        W-->>H: 未决项进入异步待办；不等待人工回复
    end
    opt 审核人员稍后处理任一 Case；自动流程不等待
        H->>W: 核实意见、纠正/补件/处置
        W->>O: 仅针对变更材料重跑受影响检查
        O-->>W: 更新发现与初审报告；保留未决项
        W-->>H: 满足审批门槛后人工提交最终意见
    end
```

“解析在审核之前”是固定顺序。三套 Case 分开运行；常见的低置信、缺坐标、局部 OCR 失败或规则依赖缺失，记录为无法比较/未核验后继续其他检查。人工复核进入异步待办，不作为自动初审的中间断点；坐标不存在或无效时显示无法定位，不画假框。只有无法读取任何材料或关键服务整体不可用等严重问题才结束自动处理，并留下明确失败结果和重试/恢复入口。

## 4. 业务审核模块内部架构图（建议优化）

```mermaid
%%{init: {'theme':'base','themeVariables':{'darkMode':true,'background':'#0d1117','primaryColor':'#1e3a8a','primaryTextColor':'#e6edf3','primaryBorderColor':'#60a5fa','lineColor':'#8b949e','secondaryColor':'#1f2937','tertiaryColor':'#111827','clusterBkg':'#111827','clusterBorder':'#30363d','edgeLabelBackground':'#0d1117'}}}%%
flowchart TB
    CASE[真实前端 Case 入口<br/>第8 / 第9 / 第10套独立运行]
    PARSE[文件解析结果<br/>字段、质量状态、页码与真实 BBox]
    SNAP[审核输入快照<br/>任务版本、原件版本、字段来源]
    subgraph WF[业务审核 Workflow：代码控制步骤与状态]
        HARD[第一层：确定性强规则<br/>由适用规则和可信字段计算]
        DM[第二层：决策模型<br/>独立验证与校准后启用]
        THRESH{适用范围匹配且校准概率 ≥ 0.9？}
        LLM[第三层：语义研判请求]
        AI[调用 AI 助手模块<br/>返回结构化意见、引用与缺口]
        OPINION[汇总审核发现<br/>通过 / 差异 / 缺证 / 未核验]
        HARD -->|规则可确定| OPINION
        HARD -->|需要语义判断| DM --> THRESH
        THRESH -->|是：记录模型意见| OPINION
        THRESH -->|否或模型未就绪| LLM --> AI -->|意见或未核验原因；失败也返回| OPINION
    end
    RAG[RAG 知识证据]
    MCP[北大法宝 MCP]
    AUTO_REPORT[自动初审报告 / 邮件草稿<br/>完整列出未决项与错误]
    NEXT[Case 自动环节完成<br/>可以切换到下一套]
    REVIEW[待复核队列<br/>审核人员查看原因、证据与原件]
    LOC{有有效页码和 BBox？}
    LOCATED[在 PDF 中定位并高亮]
    UNLOCATED[明确显示“无法定位”<br/>不得伪造高亮]
    RESOLVE[确认、更正、补件或保留未决<br/>记录人员、理由和版本]
    FINAL[人工处置、终审与审计留痕]

    CASE --> PARSE
    PARSE --> SNAP --> HARD
    SNAP -.缺字段、低置信、无定位：记录受影响项后继续.-> OPINION
    AI -.按需查询.-> RAG
    AI -.按需查法规.-> MCP
    OPINION --> AUTO_REPORT --> NEXT
    AUTO_REPORT -.未决项异步进入队列，不暂停工作流.-> REVIEW --> LOC
    LOC -->|是| LOCATED --> RESOLVE
    LOC -->|否| UNLOCATED --> RESOLVE
    RESOLVE --> FINAL
    RESOLVE -.更正或补件形成新版本后重审.-> SNAP
```

Workflow 由代码控制分支，不让模型决定是否跳过强规则。`90%` 是候选门槛，只有独立验证和校准后才能启用；决策模型未就绪时转第三层。缺字段、低置信、缺少有效 BBox 或某一检查依赖不可用时，只将受影响的检查标为“无法比较/未核验”，说明原因并继续可独立执行的检查；不弹出中途确认，也不把未核验写成通过。自动初审报告生成后 Case 即可切换，人工复核与终审异步进行；严重系统故障也必须形成有原因和下一步的结束状态，不留无限等待或无反馈断点。本图描述目标结构，不代表这些层次已全部接通。

## 5. 文件解析 / OCR 模块内部架构图（建议优化）

```mermaid
%%{init: {'theme':'base','themeVariables':{'darkMode':true,'background':'#0d1117','primaryColor':'#1e3a8a','primaryTextColor':'#e6edf3','primaryBorderColor':'#60a5fa','lineColor':'#8b949e','secondaryColor':'#1f2937','tertiaryColor':'#111827','clusterBkg':'#111827','clusterBorder':'#30363d','edgeLabelBackground':'#0d1117'}}}%%
flowchart TB
    UPLOAD[主站上传 / 补件<br/>原件、任务与材料版本]
    PREP[逐页准备<br/>原生文本与坐标 + 页面图像 + 页码<br/>有图或文本层不足时仍送 OCR]
    SWITCH{当前选择哪套 OCR 方案？<br/>运行配置可切换}

    subgraph CLOUD[方案 A：汇丰云 OCR + 多模态]
        PADDLE[汇丰云 PaddleOCR<br/>当前演示默认，已部署]
        PBLOCKS[OCR 文字块 / 真实 BBox / 分数]
        PADDLE --> PBLOCKS
    end
    subgraph TEXTIN[方案 B：TextIn xParse + 多模态]
        XPARSE[合合信息 TextIn xParse OCR<br/>当前备用，额度有限]
        XBLOCKS[OCR 文字块 / 真实 BBox / 分数]
        XPARSE --> XBLOCKS
    end

    MERGE[页面证据合并<br/>原生文本 + 选中 OCR + 页面图像]
    MM[DeepSeek V4.1 Flash 多模态字段理解与视觉复核<br/>字段类型、表格、选项、疑点]
    CHECK[确定性质量校验<br/>来源、类型、页码/BBox、冲突、完整性]
    RESULT[解析回执<br/>字段、原始值、置信度、质量告警]
    REVIEW[待核实事项<br/>说明原因与证据；无法定位就明确提示]
    AUDIT[业务审核 / 规则引擎<br/>消费字段与证据，不把未决项当作通过]

    UPLOAD --> PREP --> SWITCH
    SWITCH -->|A：当前默认| PADDLE
    SWITCH -->|B：需要时切换| XPARSE
    PREP -->|原生文本与图像始终保留| MERGE
    PBLOCKS --> MERGE
    XBLOCKS --> MERGE
    MERGE --> MM --> CHECK
    CHECK -->|质量可用| RESULT --> AUDIT
    CHECK -->|低质量、缺证或冲突| REVIEW --> AUDIT
```

解析模块有两套可切换的完整组合：**汇丰云 PaddleOCR + DeepSeek V4.1 Flash 多模态**、**TextIn xParse + DeepSeek V4.1 Flash 多模态**。当前演示默认使用已经部署的 PaddleOCR；xParse 作为额度有限但可随时切换的备用方案。两套方案共用后面的字段理解、视觉复核和质量校验。原生文本和页面图像始终保留；页面有图或文本层不足时，仍对页面图像调用当前选中的 OCR，再由同一 DeepSeek 模型完成字段归一化和视觉兜底。图像请求仍需按真实端点做一次能力验收；若服务拒绝图片，必须记录为未核验，不能静默换模型或伪造结果。质量告警随待核实状态进入审核，不阻断材料入库，也不伪造定位；未决必需事实不能自动通过。本图描述模块边界，实际调用结果以第 8 节和[解析验收记录](docs/file-parsing/验收记录.md)为准。

## 6. AI 助手（慧眼）模块内部架构图（建议优化）

```mermaid
%%{init: {'theme':'base','themeVariables':{'darkMode':true,'background':'#0d1117','primaryColor':'#1e3a8a','primaryTextColor':'#e6edf3','primaryBorderColor':'#60a5fa','lineColor':'#8b949e','secondaryColor':'#1f2937','tertiaryColor':'#111827','clusterBkg':'#111827','clusterBorder':'#30363d','edgeLabelBackground':'#0d1117'}}}%%
flowchart TB
    C[慧眼前端 / 获准后端调用方]
    API[统一助手 API<br/>鉴权上下文、会话、run、结果校验]
    AGENT[OpenCode 外层 Agent<br/>通用任务推理与工具选择]
    SDK[OpenCode SDK runtime<br/>AI 模块服务端执行层]
    KNOW[知识库工具适配]
    LAW[法宝 MCP 工具适配<br/>本项目唯一接入点]
    RAG[RAG 独立服务<br/>原文证据、引用、缺口]
    MCP[北大法宝 MCP 服务]
    MODEL[汇丰获准模型 API]

    C <-->|同一 V1 接口与权限校验| API
    API <-->|请求、事件与结构化结果| AGENT
    AGENT <--> SDK
    SDK <-->|模型推理| MODEL
    AGENT <-->|按需查知识 / 可补查| KNOW
    KNOW <--> RAG
    AGENT <-->|按需法规查询| LAW
    LAW <--> MCP
```

前端和获准后端调用方使用同一个助手 API，服务端负责授权和会话隔离。外层 Agent 可处理通用任务并选择工具；审核 Agent 仍拥有业务规则和审批状态，AI 建议不会直接成为审批结论。MCP 只维护这一处适配；不得同时让 AI 和 RAG 各维护一条生产法宝链路。

## 7. RAG 模块内部架构图（建议优化）

```mermaid
%%{init: {'theme':'base','themeVariables':{'darkMode':true,'background':'#0d1117','primaryColor':'#1e3a8a','primaryTextColor':'#e6edf3','primaryBorderColor':'#60a5fa','lineColor':'#8b949e','secondaryColor':'#1f2937','tertiaryColor':'#111827','clusterBkg':'#111827','clusterBorder':'#30363d','edgeLabelBackground':'#0d1117'}}}%%
flowchart TB
    CALLER[AI 模块 / 获准知识调用方]
    UI[助手内 RAG 入口<br/>资料入库 / 知识问答]
    subgraph SERVICE[RAG 独立服务：API 负责选路和返回结果]
        API[RAG HTTP API<br/>鉴权、验参、取消、结果封装]
        ING[入库流程<br/>解析 / OCR / 质量状态 / 复核]
        INDEX[索引发布<br/>切片 / Embedding / 词法索引]
        SIMPLE[基础检索 /query<br/>直接召回，不做答案推理]
        GRAPH[增强检索 LangGraph<br/>问题改写 / 混合召回 / 覆盖核对 / 有限补查]
        ANSWER[独立知识问答 /answers<br/>在证据基础上生成并校验答复]
        API --> ING --> INDEX
        API -->|/query| SIMPLE
        API -->|/retrievals| GRAPH
        API -->|/answers| GRAPH --> ANSWER
    end
    DB[(PostgreSQL + pgvector<br/>业务知识索引与元数据)]
    FILES[(私有原件存储<br/>ECS 持久化路径待验收)]
    SDK[受限检索 worker<br/>通过 SDK runtime 执行；无知识/法宝调度工具]
    MODEL[汇丰获准模型 API]

    CALLER <-->|服务端调用检索/证据/问答 API| API
    UI <-->|助手内两个入口：入库管理、知识问答| API
    ING --> FILES
    INDEX --> DB
    SIMPLE <--> DB
    GRAPH <--> DB
    GRAPH <-->|仅执行本次检索所需步骤| SDK
    ANSWER --> API
    SDK <--> MODEL
```

RAG 不再作为面向用户的独立网页产品；主站助手只保留两个入口：资料入库（上传、状态、质量提示）和知识问答（问题、证据、引用原文）。RAG 仍作为内部服务提供 `/query`、`/retrievals`、`/answers`，分别完成直接检索、证据返回和基于证据的答复。复杂检索中的 LangGraph 是受控流程编排，不等于开放式通用 Agent；它可有限改写、核对覆盖度并补查。AI 外层决定是否调用 RAG，RAG 内部只完成知识检索任务，不调用法宝 MCP，也不接管整体业务审核。原 RAG 工作台仅保留为受控开发/运维调试入口，不作为演示入口。

## 8. 当前验收状态

> 用户最新明确取消所有暂停开发限制。当前交付目标是三套真实材料连续自动初审到报告；后续人工终审保留门槛。以下为已核实证据，不以目标图代替实现。

| 范围 | 最新证据 | 仍需完成 |
|---|---|---|
| 第八套 | 新上传一页真实报关单已完成云OCR、文本字段映射、建任务和初审报告下载：107个OCR块、107个合法框；另有旧任务47项发现/37项未决的页面证据 | 正在验证完整7份新上传；单页13个字段仅为候选，不能据此声称业务比较已通过或整套已交付 |
| 第九套 | 已有任务/7份原件绑定、51项审核发现、40项未决及初审过程报告下载 | 旧回执54/54页OCR失败、无识别块；须用已核实云OCR修复并重验单价差异与金额覆盖 |
| 第十套 | 已有任务/7份原件绑定、51项审核发现、40项未决及初审过程报告下载 | 旧回执54/54页OCR失败、无识别块；须修复并重验合同号关联与金额覆盖 |
| 文件解析/OCR | 稳定提交 `1a5f0e5`；240项解析回归通过、1跳过；第八套单页真实云OCR 200、50块及50个合法框 | 接入业务工作树并验证持续隧道/服务生命周期、新上传、字段落表与自动接续 |
| 业务审核 Agent | 三套已有回执到初审报告的页面流程已测；未决项保留、最终报告门槛未绕过 | 新导入到报告的完整链路、必要专项接入及三套各自业务重点验收 |
| AI 助手内部 runtime | 稳定提交 `5702c9f`、`ee711e2`；本机8094鉴权readyz 200/401、协议2、最小真实runs SSE非空回答 | 业务消费者正式配置和实际材料调用；健康检查不能算全系统联调 |
| RAG | `7a98569`：真实HTTP+RDS/pgvector两份指定PDF入库查询通过；UI31/31；RAG客户端单次runtime健康诊断通过 | 原验收使用精确匹配的历史OCR/向量缓存；正式服务runtime配置与生成链路仍待验收，不阻塞交易材料审核 |
| 整体闭环 | 三套旧任务到初审报告已有页面证据，各模块已有稳定交付 | 新上传、真实OCR/字段、检查和报告必须连续跑通并分别留证；目前不宣称完整交付 |

低置信、缺字段、缺定位和局部失败留在初审报告及异步待办，继续其他检查；不可伪造字段、框或通过结论。严重故障明确结束原因和恢复入口。区分单测、合成数据、真实服务、真实页面与端到端证据；先完成三套自动初审闭环，再优化细节。

## 9. 模块文档与接口入口

- 文件解析：[模块架构](docs/file-parsing/模块架构.md) · [验收记录](docs/file-parsing/验收记录.md) · [业务验收操作单](docs/file-parsing/业务验收操作单.md)
- AI 助手：[AI 模块架构](docs/ai-assistant/AI模块架构.md) · [对外接口 V1](docs/ai-assistant/对外接口V1.md)
- RAG：[模块架构](code/rag-service/RAG模块架构.md) · [API 契约](code/rag-service/API_CONTRACT.md) · [流程验收报告](code/rag-service/RAG模块流程验收报告.md)
- 业务审核：[模块架构](docs/business/业务审核模块架构.md) · [测试与验收](docs/business/业务审核测试与验收.md) · [第 8-10 套材料审核流程](docs/business/第8-10套材料审核流程.md)
- 集成协作：[接口与时序](docs/integration/接口与时序.md) · [分工与验收](docs/integration/分工与验收.md)

## 10. 集成规则

- 各模块继续在各自 `lfc-*` 工作树开发；`lfc-business-review` 是业务集成与真实流程验收线，最终组内集成目标为 `lfc`。
- **不得向 `main` 提交、推送或合并**，除非用户之后再次明确授权。
- 仅在模块最小验收或完整业务闭环形成可复现里程碑后发布到对应远端 `lfc-*` 或 `lfc`；所有云端发布至少间隔 2 小时，只暂存已验收的明确文件，不强推。
- 第 8、9、10 套分别从页面导入，不串套、不预设结论。完整验收需逐份检查原因、证据和真实 PDF 位置，并完成报告导出。

## 11. 用户最新前端规划：三页审核工作台（2026-10-25）

用户在 `前端优化` 会话结合浏览器批注明确：主入口收敛为 **识别结果 / 审核 / 最终回复**；规则核对、业务审核和智能审核合为审核页，保留能力，不再维护三套用户入口。**保留每条规则折叠展开，不改成两份材料的大对照表。** 此节是最新目标规划，尚非已实现或验收结论。

- 审核页：左侧窄材料树、中间相关规则、右侧全案待确认/待补件队列。规则展开内也可 AI 交互与处理，和右侧绑定同一事项、版本、处置回执；不重复维护状态。
- 切材料只更新当前页上下文，不跳回识别页、不自动弹 PDF。当前材料标题加强，与左侧同名高亮。一条跨文件规则在各关联文件下均可见，全案只计一次；未知关联单列并排在后部，不伪造配对。
- 保留通过、不通过、提示、合计的全案统计。确定性规则由后台默认计算，适用 AI 节点由后台自动接续；前端显示真实运行及证据状态，不以旧思考流播放冒充模型执行。
- 右侧队列优先呈现阻断和可处理事项，解决后经服务端确认移至底部。已提问、已知悉、已发补件不等于已解决；中间与右侧使用同一处理组件。宽度不足时收起为浮层，不挤压中央规则。
- 基于本分支 `ab05777` 的源码核查发现 legacy 与 C1 两套 DTO/接口边界；自动 AI、逐条问答、事项映射和处置版本必须先由业务审核线核实契约，再联调，不只拼接旧页签。

完整分析、页面行为、接口缺口、实施 A–D 批次及验收清单见：[前端三页审核工作台修改规划](docs/integration/前端三页审核工作台修改规划-20261025.md)。前端仍只在 `前端优化` 工作树开发，由用户/架构师集成至 `lfc`；本轮仅写规划，未更改运行页面、服务和数据库。
