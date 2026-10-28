# 境外贷款单据智能审核平台 · 后端

Python (FastAPI) + SQLAlchemy + SQLite/PostgreSQL 的后端服务，提供
文件解析、字段保存、规则与 AI 初判、API 和鉴权。实际服务与真实材料验收范围见集成记录，不凭源码结构声明全链路通过。

> 配套：前端 `../frontend/`（React18 + antd5 + Vite） · OCR 服务 `../ocr_service/`
> 规则核对对接文档：[`docs/RULE_CHECK_API.md`](docs/RULE_CHECK_API.md)

---

## 已实现

| 层 | 内容 |
|---|---|
| 数据库 | 以 `app/models.py` 和实际迁移为准；历史设计 SQL 不是当前运行表结构证明 |
| 文件解析 | `parse_agent.py` 适配解析流水线；TextIn 主、Paddle 备用，字段与来源以真实解析回执为准 |
| 规则引擎 | 注册表模式（`rules.py`）；实际启用项和执行结果以配置及运行回执为准 |
| 规则核对对接 | `rule_check_client.py` + `rule_orchestrator.py`：优先调用对方 rule_check API，不可用时回退本地引擎 |
| API | 登录、仪表盘、任务 CRUD、解析、触发核对、字段更正、业务审核运行、退回/完成/补件、结果查询 |
| 鉴权 | JWT + bcrypt + 角色权限（operator 经办人 / reviewer 审核人） |

---

## 快速开始

```bash
# 1. 安装依赖（已有 .venv）
../.venv/bin/pip install -r requirements.txt

# 2. 本地开发账号初始化（不创建演示客户或业务任务）
python -m app.seed
# 3. 启动服务（lifespan 仅自动建表）
cd backend
../.venv/bin/python -m uvicorn app.main:app --app-dir "$(pwd)" --port 8000
# 交互式 API 文档：http://127.0.0.1:8000/docs
```

> 应用启动的 `lifespan` 只执行 `create_all`，不执行 `seed()`。已有数据库变更须保留数据并使用迁移；`create_all` 不会修改已有列。

### 默认账号（种子）

| 用户名 | 密码 | 角色 | 显示名 | 权限 |
|---|---|---|---|---|
| operator | operator123 | 业务经办人 | 张三 | 上传解析、创建任务、更正字段 |
| reviewer | reviewer123 | 审核人员 | 李四 | 运行业务审核、查看结果、退回/完成 |

种子脚本只初始化本地开发账号，不创建客户、任务、单据或审核结果。业务数据必须从经授权的真实材料上传和解析流程进入。

### 调用示例

```bash
# 登录拿 token（注意：form-urlencoded，不是 JSON）
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/auth/login \
  --data-urlencode "username=reviewer" --data-urlencode "password=reviewer123" \
  | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# 读取真实上传流程返回的 task_code 后，运行完整业务审核
curl -X POST "http://127.0.0.1:8000/api/tasks/<task_code>/business-review/run" \
  -H "Authorization: Bearer $TOKEN"
```

---

## 目录结构

```
backend/
  app/
    assistant_knowledge.py 当前助手知识库检索适配
    rag_service.py       保留的 RAG 适配（非当前助手生产检索入口）
    main.py              FastAPI 入口（lifespan 仅建表、CORS；不托管样本 PDF）
    config.py            配置（DB / OCR_BASE_URL / RULE_CHECK_* / JWT）
    database.py          SQLAlchemy engine / session
    models.py            当前 ORM 模型（以源码和实际迁移为准）
    schemas.py           Pydantic DTO
    security.py          JWT + bcrypt + require_role 依赖
    seed.py              仅初始化本地账号；不生成业务数据
    parse_agent.py       解析流水线适配；任务保存由业务接口负责
    rule_check_client.py 对接对方 rule_check API（health / check / to_payload）
    rule_orchestrator.py 核对编排：对方可用→远程，否则回退本地 rule_engine
    rule_engine/
      base.py            Rule 基类 / 注册表 / 结果结构（RuleResult / DocBundle）
      rules.py           33 条规则实现
      rule_meta.py       规则展示元数据（短名/短描述/文件类型组合）
      runner.py          执行器 + 汇总
    routers/
      auth.py            登录 / me
      customers.py       客户搜索
      tasks.py           任务 CRUD / 解析 / run / 字段更正 / 业务审核运行 / 结果
  docs/
    RULE_CHECK_API.md    规则核对服务接口文档（给对方同事）
  requirements.txt
  .env.example
```

---

## 接入 RAG 知识库服务（可选）

助手默认使用任务本地证据（规则结果 + 单据字段）。配置独立 RAG 服务后，
助手的 `app/assistant_knowledge.py` 适配器获取 `business_rules` 证据供引用；知识工作台的范围选择走独立代理。`app/rag_service.py` 不是当前助手检索的生产入口。知识库配置、健康响应和真实对话验收须分开记录。

1. 独立服务配置见 `../rag-service/README.md`；当前本机 RAG 使用 8011，已有用户服务不得按本例重复启停。
2. 在本目录 `.env` 配置（模板见 `.env.example`）：

   ```
   RAG_BASE_URL=http://127.0.0.1:8011
   RAG_SERVICE_TOKEN=<与 rag-service/.env 的 SERVICE_TOKEN 一致>
   ```

3. 配置后须核对目标服务实际加载配置，再读取能力检查；`rag_available` 不保证下一次检索或对话成功。未配置/失败时保留本地任务证据及明确提醒，不能声称已检索知识库。
## 主要接口（`/api/tasks` 前缀）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/parse` | 上传文件 → OCR 解析，返回建议字段（创建前预览） |
| GET  | `/dashboard` | 仪表盘统计（各状态任务数） |
| POST | `` | 创建任务（上传即创建，自动跑首次规则核对） |
| GET  | `` | 任务列表（支持 `mine` / `customer_no` 过滤） |
| GET  | `/{task_code}` | 任务详情（含单据字段 / 定位 / 置信度 / 结果统计） |
| POST | `/{task_code}/run` | 触发规则核对（reviewer） |
| PATCH| `/{task_code}/documents/{doc_id}/fields` | 更正字段值，保存后自动重核 |
| POST | `/{task_code}/return` | 退回补件（reviewer） |
| POST | `/{task_code}/complete` | 完成审核（reviewer） |
| POST | `/{task_code}/supplement` | 经办人补件 |
| GET  | `/{task_code}/results` | 查询核对结果明细 |

> 另有 `/api/auth/*`（登录/me）、`/api/customers`（客户搜索）。
> 业务审核以 `business-review` 运行记录、finding 和审计事件为准；旧 `/ai/*` 播放接口已移除，不能用动画推进任务状态。

---

## OCR 服务对接

`parse_agent.py` 通过 `OCR_BASE_URL`（默认 `http://127.0.0.1:7888`，见 `config.py`）调用 OCR 服务：
- `POST /file/detailed` — 返回全文 + blocks（含 score / box / page，用于字段定位与置信度）
- `POST /extract` — 按单据类型提取结构化字段

OCR 服务不可达时字段值降级为 `None`、流程不阻断。OCR 服务代码见 `../ocr_service/`。

---

## 规则核对服务对接（对方同事）

本平台每次核对会把任务字段 POST 给对方 rule_check 服务；对方不可用时回退本地 `rule_engine`。

- 对接契约见 **[`docs/RULE_CHECK_API.md`](docs/RULE_CHECK_API.md)**（请求/响应结构、字段枚举、curl 自测）。
- 通过环境变量配置对方地址（`backend/.env`）：

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `RULE_CHECK_BASE_URL` | （空） | 对方服务根地址；**留空 = 走本地引擎** |
| `RULE_CHECK_HEALTH_PATH` | `/health` | 健康探测路径（GET） |
| `RULE_CHECK_PATH` | `/rule_check` | 核对路径（POST） |
| `RULE_CHECK_TIMEOUT` | `30.0` | 核对超时（秒） |
| `RULE_CHECK_HEALTH_TIMEOUT` | `3.0` | 健康探测超时（秒） |

---

## 切换到 PostgreSQL

1. 本地起 Postgres（或 Docker）：
   ```bash
   docker run -d --name loan-pg -e POSTGRES_USER=loan -e POSTGRES_PASSWORD=loan \
     -e POSTGRES_DB=loan_review -p 5432:5432 postgres:16
   ../.venv/bin/pip install psycopg2-binary
   ```
2. 复制 `.env.example` 为 `.env`，设置 `DATABASE_URL`：
   ```
   DATABASE_URL=postgresql+psycopg2://loan:loan@localhost:5432/loan_review
   ```
3. 重启服务。代码无需改动（SQLAlchemy 抽象）。连接池见 `DB_POOL_SIZE` / `DB_MAX_OVERFLOW`。

---

## 已知说明（POC 取舍）

- 建表用 `Base.metadata.create_all`，改表结构需手动删库重建（生产用 Alembic）。
- CORS 开放 `*`，生产须收敛白名单。
- JWT secret 在 `.env`，生产须用密钥管理服务。
- bcrypt 直接调用（绕过 passlib 与新版 bcrypt 的兼容问题）。
- SQL echo 默认开启，日志较多；生产可关闭。
