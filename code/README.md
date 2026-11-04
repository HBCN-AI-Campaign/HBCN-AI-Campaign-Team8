# 境外贷款单据智能审核平台

全组协作入口：[架构接线总览](../docs/integration/README.md) · [详细接口与时序](../docs/integration/接口与时序.md) · [实名分工与验收](../docs/integration/分工与验收.md)。包含现状/目标区别，不能把规划接口当已上线能力。

> HBCN AI Campaign · Team 8
> 当前链路：**上传受理与持久执行 → 解析与字段工作值 → 全量规则进入 C1/Jev/SDK → 初判与提醒落表 → 前端查改及人工终审**

一套面向境外贷款单据的智能审核系统。业务经办人上传单据后，解析链提取字段、来源与核实状态；规则引擎整理事实和计算，全量结果进入现有 C1/Jev/SDK 链产生初判及提醒，人工最后查改和终审。外部检索是否执行以授权工具的实际回执为准，不能按已删除的旧专项审核桩理解当前实现。

当前网站版本及可见限制见[2026-11-02 只读核对](../docs/integration/网站现状核对与流程文档整理-20261102.md)。下方安装命令是独立开发示例，不是当前运行站点的启停或发布手册；现有站点使用配置化数据库、持久队列与 worker，不能用新建 SQLite 或仅启动 API 代替。

自有前端已统一为 React；慧眼助手从顶栏或 `/assistant` 进入，直接使用 Ant Design X 聊天组件，通过 OpenCode runtime 调用汇丰模型 API。任务接入、SSE 契约、环境配置及联调结果见 [助手接入文档](../docs/ai-assistant/README.md) 和 [React 前端说明](frontend/README.md)。审核最终结论须由有权限人员确认。

---

## 目录结构

```
code/
├── backend/            FastAPI + SQLAlchemy + SQLite 后端
│   ├── app/
│   │   ├── main.py             应用入口（CORS / 建表 / 路由挂载 / PDF 静态托管）
│   │   ├── config.py           配置（DB、JWT）
│   │   ├── database.py         SQLAlchemy engine / session
│   │   ├── models.py           ORM 模型
│   │   ├── schemas.py          Pydantic DTO
│   │   ├── security.py         JWT + bcrypt + 角色权限
│   │   ├── seed.py             仅初始化本地开发账号，不生成业务记录
│   │   ├── parse_agent.py      文件解析与字段来源适配（实际服务状态以运行配置和回执为准）
│   │   ├── rule_engine/        规则引擎（注册表模式，实际启用项以运行记录为准）
│   │   └── routers/            auth / tasks 路由
│   ├── sample_pdfs/            历史离线测试样本（网站不托管、不回退读取）
│   ├── uploads/                经办人上传的真实 PDF（运行时按批次落盘，不入库，经 /uploads/<批次>/<file> 访问）
│   ├── requirements.txt
│   └── .env.example
└── frontend/           Vite + React 18 + TS + Ant Design 前端
    ├── src/
    │   ├── views/              登录 / 仪表盘 / 创建任务 / 任务审核（.tsx）
    │   │   └── task-object/    任务审核页的自定义 hooks（AI 会话 / 核对 / PDF 定位 / 补件）
    │   ├── components/
    │   │   └── PdfSourceViewer.tsx  PDF 预览 + 出错点高亮（pdfjs-dist）
    │   ├── stores/             zustand 状态（auth.ts）
    │   ├── router/             React Router 路由 + 鉴权守卫（ProtectedRoute）
    │   └── api.ts              axios 封装（/api 代理到后端）
    ├── package.json
    └── vite.config.ts
```

### 👥 团队协作分工

| 模块 | 文件 | 说明 |
|---|---|---|
| **解析 Agent** | `backend/app/parse_agent.py` | 上传单据 → 结构化字段与原件位置适配。是否实际调用 OCR/视觉服务由运行配置和解析回执证明，不能凭本说明宣称完成。 |
| **专项审核** | `business_review/` | 现行审核以业务审核运行记录、finding 和审计事件为准；旧的动画式专项审核适配已移除。 |
| 规则引擎 / API / 前端 | `rule_engine/` · `routers/` · `frontend/` | 源码已集成；目标环境可用性与真实业务范围须看对应验收记录。 |

> 旧智能审核接口已从当前任务路由移除；业务审核以现行 `business_review` 运行记录为准。历史接口代码和文档只作迁移参考，不能作为真实执行证据。

---

## 多文件上传与真实材料解析

创建任务支持一次上传多个文件，通过 `multipart/form-data` 提交到 `/api/parsing/runs`，再按运行编号读取状态与解析回执。可配置本机已获准的真实材料目录；未配置或加载失败时，页面提示原因并允许手动上传，不使用仓库样本替代。

**传输机制：**

```
前端 (api.ts · parseFiles)                后端 (routers/parsing.py)
─────────────────────────                ────────────────────────────────
const form = new FormData()              files: list[UploadFile] = File(...)
files.forEach(f =>                        # 同名字段 files 自动收成文件数组
  form.append('files', f))               for f in files: await f.read()
POST /api/parsing/runs                    → 保存原件并返回 run_id
GET /api/parsing/runs/{run_id}            → 返回实际状态、诊断和解析回执
```

- 多文件以同名字段 `files` 逐个提交；实际大小、类型、页数和服务额度限制以运行配置为准。
- **落盘**：每次解析生成一个批次目录 `uploads/<batch_id>/`，保存本次上传的真实 PDF；
  `pdf_file` 记为 `uploads/<batch_id>/<文件名>`，「定位原文」预览到的即本次真实上传件。
- `uploads/` 已在 `.gitignore` 中忽略（运行时产物，不入库）。

解析是否调用 OCR/视觉服务、是否成功及字段是否有证据，以对应运行回执为准；上传成功或回执状态完成不代表全部字段正确、规则通过或贷款审批完成。

---

## 定位原文（字段级 PDF 高亮）

具备有效页码和真实坐标的字段/规则证据可定位并高亮原件；缺少坐标时显示“无法定位”，不能画示例框或据此声称已经核验。

**数据链路：**

```
解析 Agent                规则引擎                   前端
──────────               ──────────                ──────────
每字段记录 source  ──►  detail 行附带 source  ──►  pdfjs 渲染 PDF
{page, bbox}            {pdf_file, page, bbox}     + 红框高亮定位
```

**字段定位结构（归一化坐标，与分辨率无关）：**

```python
# 结构示意，数值不是任何真实材料的定位证据：
source = {
    "page": 1,                        # 1-based 页码
    "bbox": [0.12, 0.30, 0.38, 0.34], # [x0,y0,x1,y1] 归一化 0~1，左上角原点
}
```

- 网站只读取真实上传原件，走带鉴权的 `/uploads/<批次>/<file>` 接口；不再提供 `/pdf/<file>` 样本路由，也不把裸文件名回退到仓库样本。
- 前端组件 `PdfSourceViewer.tsx` 用 `pdfjs-dist` 渲染指定页，并按 bbox 叠加高亮框。
- 坐标只能来自真实解析回执或有审计的人工核实；模型文本结论和缺失坐标不能生成高亮。

---

## 快速开始

### 前置要求

- **Python** ≥ 3.11（开发用 3.13）
- **Node.js** ≥ 18（含 npm）

### 1️⃣ 启动后端（终端 A）

```bash
cd backend

# 创建虚拟环境并安装依赖
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 初始化本地开发账号（不会生成客户、任务、单据或审核结果）
python -m app.seed

# 启动服务（http://127.0.0.1:8000）
uvicorn app.main:app --app-dir "$(pwd)" --port 8000
```

- 交互式 API 文档：<http://127.0.0.1:8000/docs>
- 默认使用 SQLite（零依赖，`backend/loan_review.db` 自动生成）

### 2️⃣ 启动前端（终端 B）

```bash
cd frontend

npm install        # 首次安装依赖
npm run dev        # 启动开发服务器（http://localhost:5173）
```

前端 `/api`、原件路由的代理目标由 `vite.config.ts` 中 `apiTarget` 决定；启动前核对 `HBCN_API_TARGET` 与实际后端端口。独立开发示例可使用 8000，当前本机站点使用 8001，不要因旧示例重启或占用现有服务。

### 3️⃣ 打开浏览器

访问 <http://localhost:5173>，使用下方默认账号登录。

---

## 默认账号（种子数据）

| 用户名 | 密码 | 角色 | 权限 |
|---|---|---|---|
| `operator` | `operator123` | 业务经办人（张三） | 上传解析、创建审核任务 |
| `reviewer` | `reviewer123` | 审核人员（李四） | 触发核对、查看结果、处置专项项 |

---

## 常用命令速查

| 操作 | 命令（在对应目录执行） |
|---|---|
| 后端：初始化本地开发账号 | `cd backend && python -m app.seed`（不重建或灌入业务数据） |
| 后端：启动服务 | `cd backend && uvicorn app.main:app --app-dir "$(pwd)" --port 8000` |
| 前端：安装依赖 | `cd frontend && npm install` |
| 前端：开发模式 | `cd frontend && npm run dev` |
| 前端：生产构建 | `cd frontend && npm run build` |
| 前端：预览构建产物 | `cd frontend && npm run preview` |

---

## 技术栈

**后端**：FastAPI · SQLAlchemy 2.0 · Pydantic 2 · python-jose (JWT) · bcrypt；数据库和执行后端按运行配置区分。独立 SQLite 开发方式与 PostgreSQL/Procrastinate 持久队列不能视为等价部署。

**前端**：Vite 6 · React 18 · TypeScript · zustand · React Router 6 · Ant Design 5 · axios · pdfjs-dist

---

## 配置（可选）

后端配置通过环境变量 / `.env` 文件管理。复制示例文件后按需修改：

```bash
cd backend
cp .env.example .env
```

| 变量 | 默认 | 说明 |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./loan_review.db` | 改为 `postgresql+psycopg2://...` 可切换 PostgreSQL（代码无需改动） |
| `JWT_SECRET` | `change-me-...` | 生产务必替换 |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `480` | Token 有效期（分钟） |

---

## 常见问题

- **端口被占用**：先识别该端口所属站点与进程，独立开发选择空闲端口；不按进程名批量终止既有服务。
- **改了后端代码没生效**：先核对实际启动目录、固定发布版本、重载配置和 worker；重启由该站点负责会话协调，刷新页面不能替代 API/worker 加载新版本。
- **登录接口**：使用 OAuth2 表单编码（`username=...&password=...`），非 JSON。
- **数据库结构变化**：先核对实际连接目标和备份，再使用迁移；账号初始化不替代迁移，也不应删除已有业务库。
