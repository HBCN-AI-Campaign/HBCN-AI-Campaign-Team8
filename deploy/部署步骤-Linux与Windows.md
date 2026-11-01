# 部署操作步骤（Linux / Windows）

> 适用仓库：`HBCN-AI-Campaign-Team8`（境外贷款单据智能审核平台）
> 覆盖：**backend、frontend、rag-service、ocr_service、assistant-runtime（AI runtime）**
> 本文是**纯操作手册**：按编号一步步执行，每步给出命令和期望结果。不提供可执行脚本——命令都由操作人自己敲，便于逐步核对与审计。
> 文中"已验证"指读代码/配置确认过，不代表已在目标机跑过；落地以第 7 节验收清单为准。

---

## 1. 先看清要部署什么

| 组件 | 目录 | 端口 | 栈 | 暴露公网 |
|---|---|---|---|---|
| ocr_service | `code/ocr_service` | 7888 | Python + PaddleOCR | ❌ 回环/内网 |
| rag-service | `code/rag-service` | 8011 | FastAPI + PostgreSQL/pgvector | ❌ |
| assistant-runtime | `code/assistant-runtime` | 8090 | Bun + OpenCode SDK | ❌ |
| backend | `code/backend` | 8000（双实例则 8001/8002） | FastAPI + SQLAlchemy | ❌ 仅经反代 |
| backend worker | `code/backend` | 无端口 | procrastinate | ❌ |
| frontend | `code/frontend` | 构建为静态文件，由 nginx 80/443 托管 | Vite + React | ✅ 唯一入口 |

**启动顺序**：`ocr → rag → runtime → backend → worker → nginx`
**停止顺序**：反过来。

runtime 必须在 backend 之前起：backend 的 C1 审核与助手都通过 `ASSISTANT_RUNTIME_URL` 调用它，起晚了首轮请求会 fail-closed 成"需复核"。

### 1.1 必须一致的配置（配错就静默出问题）

| 项 | 规则 |
|---|---|
| `DATABASE_URL` ↔ `BUSINESS_EXECUTION_MODE` | `sqlite://` 必须配 `isolated_test`；`postgresql+psycopg2://` 必须配 `postgres`。不匹配启动即抛 `RuntimeError` |
| `BUSINESS_DATABASE_SCHEMA` | 必须是**已建好的非 public** schema，且不能以 `hbcn_rag` / `rag_` / `pg_` 开头；启动校验 `current_schema()` |
| `ASSISTANT_RUNTIME_TOKEN` | backend / runtime / rag-service **三处同值** |
| RAG 令牌 | backend `RAG_SERVICE_TOKEN` = rag `SERVICE_TOKEN` = runtime `RAG_SERVICE_TOKEN` |
| `PARSER_OCR_PROVIDER` ↔ `PARSER_TEXTIN_UPLOAD_AUTHORIZED` ↔ `OCR_BASE_URL` | 见 §8.2，配错会导致**所有页解析失败且不回退** |
| `AI_MODEL` | 受白名单约束（当前 `deepseek-v4.1-flash`），写错型号 runtime fail-closed |
| `EMBEDDING_DIMENSIONS` ↔ `RAG_VECTOR_TABLE` | 换 Embedding 模型必须用新表重新导入 |

---

## 2. 部署前先把 8 个值定下来

后面所有改动都归到这 8 个值上，§6 的清单就是它们的展开。

| # | 值 | 举例 | 谁提供 |
|---|---|---|---|
| 1 | 域名 / 主机 | `app.example.com` 或 `10.0.0.12` | 项目组 |
| 2 | PG 地址 / 库 / 用户 | `pgm-xxx.rwlb.rds.aliyuncs.com` / `team08` / `team08` | 资源管理员 |
| 3 | 业务 schema 名 | `hbcn_business` | 部署方（需新建） |
| 4 | RAG schema 名 | `hbcn_rag` | 已有可复用，不得清理 |
| 5 | 模型端点 + Key | 百炼 workspace 兼容端点 | 项目组 |
| 6 | OCR 形态 | 本机 Paddle / 远端网关 / TextIn | 部署方 |
| 7 | 挂载路径 | `/` 或 `/trial/` | 项目组 |
| 8 | 三个服务令牌 | `openssl rand -hex 32` 生成 | 部署方 |

---

## 3. Linux 操作步骤（Ubuntu 22.04 / 24.04）

> 目标机若**已有别人在跑的 80/8000 服务**（项目文档里记录过这种情况），先做完 Step 1 并找负责人确认维护窗口，不要直接覆盖。

### Step 1　只读盘点，确认不动别人的服务

```bash
cat /etc/os-release; id; df -h; free -h; nproc
sudo ss -lntp
sudo systemctl --type=service --state=running
ps -ef --forest | head -40
```

**期望**：确认 `80 / 443 / 8000 / 8001 / 8002 / 8011 / 8090 / 7888` 哪些已被占用、分别属于谁。已占用的端口后面要么避开，要么走维护窗口。
**顺便记下磁盘余量**：代码+venv ≈ 2GB，PaddleOCR 模型 ≈ 1GB，`uploads/`、`parser_data/`、RAG 原件按材料量另算。

### Step 2　安装系统依赖

```bash
sudo apt update
sudo apt install -y python3.12 python3.12-venv python3-pip git nginx curl build-essential libpq-dev ca-certificates

# Node 20（前端构建）
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs && node -v && npm -v
```

**期望**：`python3.12 --version`、`node -v`（≥18）、`nginx -v` 均正常输出。

### Step 3　建立专用运行账号与持久目录

```bash
sudo useradd --system --home-dir /var/lib/hbcn --shell /usr/sbin/nologin hbcn
sudo install -d -o hbcn -g hbcn -m 0750 /var/lib/hbcn/uploads
sudo install -d -o hbcn -g hbcn -m 0750 /var/lib/hbcn/parser_data
sudo install -d -o hbcn -g hbcn -m 0750 /var/lib/hbcn/rag
sudo install -d -o hbcn -g hbcn -m 0750 /var/lib/hbcn/logs
sudo install -d -o root -g hbcn -m 0750 /etc/hbcn
sudo install -d -o www-data -g www-data -m 0700 /var/lib/hbcn-nginx
sudo install -d -o www-data -g www-data -m 0700 /var/lib/hbcn-nginx/body
sudo install -d -o www-data -g www-data -m 0700 /var/lib/hbcn-nginx/proxy
```

**为什么**：`/etc/hbcn` 是配置与密钥目录（root 所有、组可读）；`/var/lib/hbcn` 是可写状态目录（上传件、解析回执、RAG 原件）；`/var/lib/hbcn-nginx` 是 nginx 落临时文件的地方（属主不对 → 大文件上传 500，见 §8.1）。

### Step 4　安装 Bun（AI runtime 用）

```bash
curl -fsSL https://bun.sh/install | bash
sudo cp ~/.bun/bin/bun /usr/local/bin/bun && sudo chmod 0755 /usr/local/bin/bun
/usr/local/bin/bun --version
```

**为什么放到 `/usr/local/bin`**：systemd 的 `ExecStart` 不读用户 shell 的 PATH，必须用绝对路径。

### Step 5　放置代码（版本目录 + current 软链）

```bash
sudo install -d -o hbcn -g hbcn /opt/hbcn/releases
sudo -u hbcn git clone https://github.com/HBCN-AI-Campaign/HBCN-AI-Campaign-Team8.git \
     /opt/hbcn/releases/20261101-01
cd /opt/hbcn/releases/20261101-01 && git rev-parse HEAD     # ← 记下 commit，回滚要用
sudo ln -sfn /opt/hbcn/releases/20261101-01 /opt/hbcn/current
```

**要求**：不要在别人正在跑的目录里 `git pull`；每次发布新建目录、切软链，旧目录保留用于回滚。

### Step 6　把运行时可写目录链到持久盘

```bash
sudo -u hbcn ln -sfn /var/lib/hbcn/uploads     /opt/hbcn/current/code/backend/uploads
sudo -u hbcn ln -sfn /var/lib/hbcn/parser_data /opt/hbcn/current/code/backend/parser_data
sudo -u hbcn ln -sfn /var/lib/hbcn/rag         /opt/hbcn/current/code/rag-service/data
ls -l /opt/hbcn/current/code/backend/ | grep -E 'uploads|parser_data'
```

**为什么**：后端的上传目录在 `config.py` 里写死为 `backend/uploads`，而 `/opt/hbcn` 会被 systemd 设为只读（`ProtectSystem=strict`）。软链到 `/var/lib/hbcn` 才能在加固前提下写盘。换版本时软链会随新目录重建，**历史文件仍在 `/var/lib/hbcn`，不会丢**。

### Step 7　准备数据库

**A. PostgreSQL（生产）**

```bash
psql "postgresql://<USER>:<PASSWORD>@<PGHOST>:5432/<DB>" \
  -c "CREATE SCHEMA IF NOT EXISTS hbcn_business AUTHORIZATION <USER>;"
```

**期望**：`CREATE SCHEMA`。表**不要手写 DDL**，留给 Step 9 的迁移命令建。

**B. SQLite（单机演示/验收）**：跳过本步。用 `DATABASE_URL=sqlite:///./loan_review.db` + `BUSINESS_EXECUTION_MODE=isolated_test`，首次 seed 自动建表。

### Step 8　安装 backend 依赖

```bash
cd /opt/hbcn/current/code/backend
sudo -u hbcn python3.12 -m venv .venv
sudo -u hbcn .venv/bin/python -m pip install -U pip
sudo -u hbcn .venv/bin/python -m pip install -r requirements.txt
sudo -u hbcn .venv/bin/python -m pip check
```

**期望**：`pip check` 输出 `No broken requirements found.`

### Step 9　写 backend 配置并完成库初始化

创建 `/etc/hbcn/backend.env`（用编辑器写入，内容如下，按注释替换尖括号值）：

```dotenv
# ---- 数据库（二选一，整块切换）----
DATABASE_URL=postgresql+psycopg2://<USER>:<PASSWORD>@<PGHOST>:5432/<DB>
BUSINESS_EXECUTION_MODE=postgres
BUSINESS_DATABASE_SCHEMA=hbcn_business
# 演示机改成：
# DATABASE_URL=sqlite:///./loan_review.db
# BUSINESS_EXECUTION_MODE=isolated_test
# BUSINESS_DATABASE_SCHEMA=

DB_POOL_SIZE=5
DB_MAX_OVERFLOW=5
DB_POOL_PRE_PING=true
BUSINESS_WORKER_CONCURRENCY=2
BUSINESS_MAX_ATTEMPTS=3
BUSINESS_STALLED_HEARTBEAT_SECONDS=60

# ---- JWT ----
JWT_SECRET=<openssl rand -hex 32 的输出>
ACCESS_TOKEN_EXPIRE_MINUTES=480
DEBUG=false

# ---- OCR / 解析 ----
OCR_BASE_URL=http://127.0.0.1:7888
PARSER_OCR_PROVIDER=paddle
PARSER_TEXTIN_UPLOAD_AUTHORIZED=false
PARSER_REQUEST_TIMEOUT=120
PARSER_MAX_PAGES=80
PARSER_MAX_FILES=12
PARSER_SEMANTIC_MODEL=deepseek-v4.1-flash
PARSER_VISION_MODEL=qwen3.8-flash
PARSER_VISION_IMAGE_ENABLED=false
# PARSER_VISION_BASE_URL=https://<workspace-id>.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
# PARSER_VISION_API_KEY=<secret>
# TEXTIN_APP_ID=<secret>
# TEXTIN_SECRET_CODE=<secret>

# ---- 下游服务（令牌三处一致）----
ASSISTANT_RUNTIME_URL=http://127.0.0.1:8090
ASSISTANT_RUNTIME_TOKEN=<令牌A>
RAG_BASE_URL=http://127.0.0.1:8011
RAG_SERVICE_TOKEN=<令牌B>
RAG_REQUEST_TIMEOUT=300
ASSISTANT_RAG_REQUEST_TIMEOUT=300
AI_REQUEST_TIMEOUT=45

# ---- C1 二次判断 ----
BUSINESS_REVIEW_C1_ENABLED=true
BUSINESS_REVIEW_JEV_BASE_URL=https://ergouzi.life/v1
BUSINESS_REVIEW_JEV_API_KEY=<secret>
BUSINESS_REVIEW_C1_TIMEOUT=60
BUSINESS_REVIEW_C1_GLM_TIMEOUT=120
# 留空 = C1 的大模型调用走 assistant-runtime（推荐）
BUSINESS_REVIEW_LLM_BASE_URL=
BUSINESS_REVIEW_LLM_API_KEY=

# ---- 外部规则核对（留空 = 用本地内置引擎）----
RULE_CHECK_BASE_URL=
RULE_CHECK_HEALTH_PATH=/health
RULE_CHECK_PATH=/rule_check
RULE_CHECK_TIMEOUT=30
RULE_CHECK_HEALTH_TIMEOUT=3

# ---- 可选：本机真实材料目录 ----
BUSINESS_MATERIALS_ROOT=
BUSINESS_REVIEW_CASES_FILE=
```

```bash
sudo chown root:hbcn /etc/hbcn/backend.env
sudo chmod 0640 /etc/hbcn/backend.env
```

**PostgreSQL 模式**：执行迁移（建业务表 + alembic + 队列表）

```bash
sudo -u hbcn bash -c 'set -a; . /etc/hbcn/backend.env; set +a; \
  cd /opt/hbcn/current/code/backend && .venv/bin/python -m app.execution.migrate'
```

**期望**：`Business and Procrastinate schemas migrated; no business records generated`
SQLite 模式跳过这条。需要把旧 SQLite 数据搬进 PG 时加 `--sqlite-source=/path/loan_review.db`。

**初始化账号**（两种模式都要，幂等）

```bash
sudo -u hbcn bash -c 'set -a; . /etc/hbcn/backend.env; set +a; \
  cd /opt/hbcn/current/code/backend && .venv/bin/python -m app.seed'
```

**期望**：`✓ 已创建本地开发账号 operator / reviewer`，或 `· 用户已存在，跳过账号初始化`。

> 注意：pydantic 读的是**当前工作目录下的 `.env`**，systemd 用 `EnvironmentFile=` 注入。手工跑命令必须按上面 `set -a; . <env>` 的方式加载，否则会去读 `code/backend/.env`（可能还是开发时那份）。

### Step 10　注册 backend 服务

创建 `/etc/systemd/system/hbcn-backend.service`：

```ini
[Unit]
Description=HBCN backend API (FastAPI)
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=hbcn
Group=hbcn
WorkingDirectory=/opt/hbcn/current/code/backend
EnvironmentFile=/etc/hbcn/backend.env
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/hbcn/current/code/backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
Restart=on-failure
RestartSec=5
TimeoutStopSec=60
KillMode=control-group
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/hbcn
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hbcn-backend
sleep 3
curl -s http://127.0.0.1:8000/api/health
curl -s http://127.0.0.1:8000/api/meta | head -c 300
sudo journalctl -u hbcn-backend -n 40 --no-pager
```

**期望**：`{"status":"ok",...}`；日志无 `RuntimeError`。

**注意两点**：
- `--workers 1` 是刻意的：解析侧每进程一次只发一个 OCR 请求，多进程会成倍打到 Paddle；SQLite 模式完全不支持多进程。要加并发请先评估 OCR/DB 承载。
- 双实例部署（8001/8002，仓库 `deploy/ubuntu/deploy.sh` 那套）就把端口和环境文件各复制一份，`EnvironmentFile=` 指向不同文件。

### Step 11　注册 worker 服务（仅 PostgreSQL 模式）

```bash
sudo tee /etc/systemd/system/hbcn-worker.service >/dev/null <<'EOF'
[Unit]
Description=HBCN business execution worker (procrastinate)
Wants=network-online.target
After=network-online.target
Requires=hbcn-backend.service

[Service]
Type=simple
User=hbcn
Group=hbcn
WorkingDirectory=/opt/hbcn/current/code/backend
EnvironmentFile=/etc/hbcn/backend.env
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/hbcn/current/code/backend/.venv/bin/python -m app.execution.worker
Restart=always
RestartSec=10
TimeoutStopSec=120
KillMode=control-group
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/hbcn

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now hbcn-worker
sudo journalctl -u hbcn-worker -n 40 --no-pager
```

**期望**：日志里出现 worker 启动、监听队列 `hbcn_business`。**判定标准**：如果不起这个服务，前端上传后任务会一直"处理中"（接口 202 成功但没有消费方）——这是 PostgreSQL 模式最常见的"部署完了但用不了"。
SQLite 模式用 `InMemoryConnector`，任务在 API 进程内跑完，**不要**注册这个服务，起了也没有任务可领。

### Step 12　构建并部署前端

```bash
cd /opt/hbcn/current/code/frontend
sudo -u hbcn npm ci                      # 不能用 --omit=dev，tsc 在 devDependencies
sudo -u hbcn npm run build               # 根路径部署
# 子路径（如 /trial/）改成：sudo -u hbcn npm run build:trial

sudo install -d -o www-data -g www-data /opt/hbcn/instance-a/dist
sudo rm -rf /opt/hbcn/instance-a/dist/*
sudo cp -r dist/. /opt/hbcn/instance-a/dist/
sudo chown -R www-data:www-data /opt/hbcn/instance-a/dist
ls /opt/hbcn/instance-a/dist/index.html
```

**关键认知**：`HBCN_API_TARGET` 只作用于 `npm run dev` 的代理，**不进生产产物**。生产环境浏览器请求同源 `/api`、`/uploads`，由 nginx 转发——所以"后端换端口"不需要重新构建前端，只改 nginx（见 §6.2 场景 A）。

### Step 13　部署 OCR 服务

```bash
cd /opt/hbcn/current/code/ocr_service
sudo -u hbcn python3.12 -m venv .venv
sudo -u hbcn .venv/bin/python -m pip install paddlepaddle==3.2.1 \
  -i https://www.paddlepaddle.org.cn/packages/stable/cpu/
sudo -u hbcn .venv/bin/python -m pip install "paddleocr>=3.7" python-docx openpyxl pdfplumber \
  fastapi uvicorn python-multipart requests

# 预热模型（首次约 140MB，下到 ~/.paddlex/official_models）
sudo -u hbcn env PADDLE_PDX_MODEL_SOURCE=BOS PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
  .venv/bin/python -c "from ocr_service.ocr_engine import get_engine; get_engine()._ensure()"
```

**期望**：`模型就绪`。

注册服务，创建 `/etc/systemd/system/ocr-service.service`：

```ini
[Unit]
Description=OCR Document Recognition Service
After=network.target

[Service]
User=hbcn
WorkingDirectory=/opt/hbcn/current/code/ocr_service
Environment=PADDLE_PDX_MODEL_SOURCE=BOS
Environment=PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True
ExecStart=/opt/hbcn/current/code/ocr_service/.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 7888
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now ocr-service
curl -s http://127.0.0.1:7888/health
```

**两个提醒**：
- 监听 `127.0.0.1` 而不是 `0.0.0.0`。该服务**没有鉴权**，仓库自带的 `deploy/setup.sh` 会起在 `0.0.0.0:7888` 并提示放行安全组——生产别这么做。跨机访问走内网地址 + 安全组白名单。
- 没有预热就上线，首个请求会等到超时（Paddle 在下载模型）。

### Step 14　部署 AI runtime

```bash
cd /opt/hbcn/current/code/assistant-runtime
sudo -u hbcn /usr/local/bin/bun install --frozen-lockfile
sudo -u hbcn /usr/local/bin/bun run typecheck
sudo -u hbcn /usr/local/bin/bun run build        # 产出 dist/，下面 unit 跑的就是 dist/index.js
ls -d .opencode/skills/*                          # 必须看到 7 个业务 skill 目录
```

创建 `/etc/hbcn/runtime.env`：

```dotenv
AI_BASE_URL=https://<workspace-id>.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
AI_API_KEY=<secret>
AI_MODEL=deepseek-v4.1-flash
ASSISTANT_RUNTIME_HOST=127.0.0.1
ASSISTANT_RUNTIME_PORT=8090
ASSISTANT_RUNTIME_TOKEN=<令牌A>          # 与 backend 同值
AI_REQUEST_TIMEOUT_MS=40000
ASSISTANT_RUNTIME_MAX_CONCURRENT_RUNS=4
PKULAW_MCP_TOKEN=
RAG_BASE_URL=http://127.0.0.1:8011
RAG_SERVICE_TOKEN=<令牌B>
```

```bash
sudo chown root:hbcn /etc/hbcn/runtime.env && sudo chmod 0640 /etc/hbcn/runtime.env
sudo cp /opt/hbcn/current/code/assistant-runtime/deploy/hbcn-assistant-runtime.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hbcn-assistant-runtime
```

**期望**：

```bash
curl -s http://127.0.0.1:8090/healthz
# {"status":"ok","configured":true,"model":"deepseek-v4.1-flash",...}
curl -s -H "Authorization: Bearer <令牌A>" http://127.0.0.1:8090/readyz
# {"status":"ready","configured":true,...}
```

`configured:false` 或 `503` = 模型地址/Key/型号有一项没对上；`401` = 令牌与 backend 不一致。

**仓库里的 unit 有两处要看**：`ExecStart=/usr/local/bin/bun run dist/index.js`（所以必须先 `bun run build`，只想跑源码就改成 `bun run src/index.ts`）；`ReadWritePaths=/var/lib/hbcn-assistant-runtime`（改过 `StateDirectory` 就同步改这里）。

### Step 15　部署 RAG 服务

```bash
cd /opt/hbcn/current/code/rag-service
sudo -u hbcn python3.12 -m venv .venv
sudo -u hbcn .venv/bin/python -m pip install -r requirements.txt

# UI 产物由后端在 /ui/ 提供，必须在构建前完成
cd ui && sudo -u hbcn npm ci && sudo -u hbcn npm run build && cd ..
ls app/static/ui-build/index.html
```

创建 `/etc/hbcn/rag-db.resource`（密码放这里，不放 env）：

```dotenv
PGHOST=<PGHOST>
PGPORT=5432
PGDATABASE=<DB>
PGUSER=<USER>
PGPASSWORD=<PASSWORD>
```

```bash
sudo chown root:hbcn /etc/hbcn/rag-db.resource && sudo chmod 0640 /etc/hbcn/rag-db.resource
```

创建 `/etc/hbcn/rag.env`：

```dotenv
SERVICE_TOKEN=<令牌B>
RAG_ENGINE=postgres
RAG_DATABASE_RESOURCE_FILE=/etc/hbcn/rag-db.resource
RAG_DATABASE_SCHEMA=hbcn_rag
RAG_VECTOR_TABLE=chunks_v1
RAG_POSTGRES_SSLMODE=require            # RDS 不支持 TLS 时改 disable，需资源管理员确认
EMBEDDING_DIMENSIONS=1024
BAILIAN_BASE_URL=https://<workspace-id>.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
BAILIAN_API_KEY=<secret>
EMBEDDING_MODEL=qwen3.7-text-embedding-flash
ASSISTANT_RUNTIME_URL=http://127.0.0.1:8090
ASSISTANT_RUNTIME_TOKEN=<令牌A>
RAG_ANSWER_TIMEOUT_SECONDS=90
RAG_TOTAL_TIMEOUT_SECONDS=240
RAG_DATA_DIR=/var/lib/hbcn/rag
MAX_UPLOAD_BYTES=52428800
OCR_BASE_URL=http://127.0.0.1:7888      # 不做扫描件入库可留空
OCR_ENDPOINT_PATH=/analyze
RAG_SEARCH_MODE=vector
RAG_REFERENCES_ENABLED=false
RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE=
PKULAW_MCP_ENABLED=false
RAG_RERANK_PROVIDER=disabled
```

```bash
sudo chown root:hbcn /etc/hbcn/rag.env && sudo chmod 0640 /etc/hbcn/rag.env
sudo cp /opt/hbcn/current/code/rag-service/deploy/hbcn-rag.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hbcn-rag
```

**期望**：

```bash
curl -s http://127.0.0.1:8011/health
curl -s -H "Authorization: Bearer <令牌B>" http://127.0.0.1:8011/api/v1/ready
```

`/health` 只证明进程活着；`/api/v1/ready` 才实查数据库、pgvector、列维度和 SDK。

**单实例约束**：启动会把上次"处理中"的记录标为中断，两个实例共享同一 schema 会互相误杀任务。不能只加 `--workers` 就宣称支持并发。

### Step 16　配置 nginx 并放通入口

创建 `/etc/nginx/sites-available/hbcn.conf`（替换 `<DOMAIN>`、`<BACKEND_PORT>`）：

```nginx
server {
    listen 80;
    server_name <DOMAIN>;

    root /opt/hbcn/instance-a/dist;
    index index.html;

    client_max_body_size 200m;

    client_body_temp_path /var/lib/hbcn-nginx/body;
    proxy_temp_path       /var/lib/hbcn-nginx/proxy;

    location / {
        try_files $uri $uri/ /index.html;
        add_header Cache-Control "no-cache, must-revalidate";
    }

    location /assets/ {
        expires 30d;
        add_header Cache-Control "public, max-age=31536000, immutable";
    }

    location /api/ {
        proxy_pass http://127.0.0.1:<BACKEND_PORT>;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_cache off;
        proxy_set_header Connection '';
        proxy_connect_timeout 60s;
        proxy_send_timeout 3600s;
        proxy_read_timeout 3600s;
    }

    location /uploads/ {
        proxy_pass http://127.0.0.1:<BACKEND_PORT>;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 600s;
    }
}
```

```bash
sudo ln -sfn /etc/nginx/sites-available/hbcn.conf /etc/nginx/sites-enabled/hbcn.conf
sudo nginx -t
sudo systemctl reload nginx
```

**四条不能省**（都是踩过的坑）：
- `client_max_body_size 200m`：默认 1m，多份 PDF 直接 413（后端批上限 100MB）。
- `/api/` 的 `proxy_buffering off`：助手的 SSE 走 `/api/assistant/sessions/{id}/messages/stream`，缓冲开着前端收不到增量。
- `proxy_read_timeout 3600s`：单份 45 页材料解析可达数分钟。
- `client_body_temp_path` 目录属主：属主错时超过缓冲的请求落不了临时文件，返回 **500 而不是 413**（§8.1）。

HTTPS（有域名时）：

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d <DOMAIN>
```

**子路径部署**（同一域名下已有别的站点，不能独占 `/`）：
前端改 `npm run build:trial`，nginx 增加 `location /trial/ { alias /opt/hbcn/instance-a/dist/; try_files $uri $uri/ /trial/index.html; }`。`/api`、`/uploads` 一般保持不变——前端请求的是同源绝对路径。**把 `/api` 也挪到 `/trial/api` 是高危改动**（要 rewrite 去前缀 + 构建期同步改前端常量），典型症状是"页面 200、接口 404"，除非硬性要求不建议。

---

## 4. Windows 操作步骤（Server 2022 / Win10-11）

先选形态：

| 形态 | 数据库 | worker | 适用 |
|---|---|---|---|
| **A 单机验收/演示** | SQLite + `isolated_test` | 不需要 | 单机跑通第 8/9/10 套材料 |
| **B 接生产库** | PostgreSQL + `postgres` | **必须起** | 与 Linux 生产共用库（务必确认不会双写打架） |

> 同一台 Windows 和 Linux 不要同时以 `postgres` 模式连**同一个业务 schema**：procrastinate 队列会互相抢任务。SQLite 文件更是绝对不能共享。

### Step 1　安装前置软件

| 软件 | 版本 | 校验命令 |
|---|---|---|
| Python | 3.12（backend/rag），3.10+ 可跑 ocr | `python --version` |
| Node.js | 20 LTS 或 22 | `node -v` / `npm -v` |
| Bun | 1.4.x（可选，没有就用 `npx bun`） | `bun --version` |
| PostgreSQL | 16 + pgvector（仅形态 B） | `psql --version` |

装完新开一个终端让 PATH 生效。

### Step 2　放置代码

```powershell
mkdir C:\hbcn
cd C:\hbcn
git clone https://github.com/HBCN-AI-Campaign/HBCN-AI-Campaign-Team8.git
cd C:\hbcn\HBCN-AI-Campaign-Team8
git rev-parse HEAD        # 记下 commit
```

**路径要求**：用 `C:\hbcn`，不要带空格或中文（Paddle、bun 的历史踩坑点）。

### Step 3　逐个服务建虚拟环境并装依赖

```powershell
# backend
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -U pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pip check

# rag-service
cd ..\rag-service
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd ui
npm ci ; npm run build ; cd ..
dir app\static\ui-build\index.html

# ocr_service
cd ..\ocr_service
python -m venv .venv
.venv\Scripts\python.exe -m pip install paddlepaddle==3.2.1 -i https://www.paddlepaddle.org.cn/packages/stable/cpu/
.venv\Scripts\python.exe -m pip install "paddleocr>=3.7" python-docx openpyxl pdfplumber fastapi uvicorn python-multipart requests

# frontend
cd ..\frontend
npm ci
# 需要静态产物时：
# npm run build        (根路径)  或  npm run build:trial (子路径)

# assistant-runtime
cd ..\assistant-runtime
bun install --frozen-lockfile
bun run build
dir .opencode\skills
```

**期望**：三个 `.venv\Scripts\python.exe` 都存在；`app\static\ui-build\index.html` 存在；`.opencode\skills` 下有 7 个目录。

> Linux 的 `.venv` 拷到 Windows 直接失效，必须各建各的。

### Step 4　写各服务的 `.env`

每个服务**在自己的目录下**读 `.env`（pydantic 的 `env_file=".env"` 是相对当前工作目录），所以配置文件分散放，不集中：

- `C:\hbcn\HBCN-AI-Campaign-Team8\code\backend\.env`
- `...\code\assistant-runtime\.env`
- `...\code\rag-service\.env`

内容与 §3 Step 9 / Step 14 / Step 15 完全一致，只改三处：`DATABASE_URL` 用形态 A 或 B；`OCR_BASE_URL=http://127.0.0.1:7888`；RAG 的 `RAG_DATA_DIR=data`（相对 rag-service 目录）。

形态 B 还要先建 schema 并迁移：

```powershell
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\backend
.venv\Scripts\python.exe -m app.execution.migrate
.venv\Scripts\python.exe -m app.seed
```

形态 A 只需要 seed：

```powershell
.venv\Scripts\python.exe -m app.seed
```

**期望**：`✓ 已创建本地开发账号 operator / reviewer`。

### Step 5　按顺序启动（演示就用多个终端窗口）

**终端 1 — OCR（7888）**

```powershell
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\ocr_service
$env:PADDLE_PDX_MODEL_SOURCE="BOS"
$env:PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True"
.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 7888
```

首次启动会下载约 140MB 模型，等到出现 `Uvicorn running on http://127.0.0.1:7888`。

**终端 2 — RAG（8011）**

```powershell
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\rag-service
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --workers 1
```

**终端 3 — AI runtime（8090）**

```powershell
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\assistant-runtime
bun run src/index.ts
# 没装 bun：npx bun run src/index.ts
```

期望输出：`OpenCode assistant runtime listening on 127.0.0.1:8090`

**终端 4 — backend（8000）**

```powershell
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\backend
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**终端 5 — worker（仅形态 B）**

```powershell
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\backend
.venv\Scripts\python.exe -m app.execution.worker
```

**终端 6 — frontend（5173，开发/演示用）**

```powershell
cd C:\hbcn\HBCN-AI-Campaign-Team8\code\frontend
npm run dev
```

访问 `http://127.0.0.1:5173`。vite 已把 `/api`、`/uploads` 代理到 8000（超时 900s），不需要额外配 CORS。

### Step 6　健康检查（另开一个终端）

```powershell
curl.exe -s http://127.0.0.1:7888/health
curl.exe -s http://127.0.0.1:8011/health
curl.exe -s http://127.0.0.1:8090/healthz
curl.exe -s http://127.0.0.1:8000/api/health
curl.exe -s -H "Authorization: Bearer <令牌B>" http://127.0.0.1:8011/api/v1/ready
curl.exe -s -H "Authorization: Bearer <令牌A>" http://127.0.0.1:8090/readyz
```

**期望**：前四个 200；两个 ready 分别是 `status: ready` 与 `configured: true`。

### Step 7　当正式服务器用：注册成 Windows 服务

装 NSSM（https://nssm.cc/download），解压后把 `nssm.exe` 放到 `C:\tools\nssm\`，然后逐个注册（在管理员 PowerShell 里）：

```powershell
$nssm = "C:\tools\nssm\nssm.exe"

# backend
& $nssm install hbcn-backend "C:\hbcn\HBCN-AI-Campaign-Team8\code\backend\.venv\Scripts\python.exe" "-m uvicorn app.main:app --host 127.0.0.1 --port 8000"
& $nssm set hbcn-backend AppDirectory "C:\hbcn\HBCN-AI-Campaign-Team8\code\backend"
& $nssm set hbcn-backend AppStdout "C:\hbcn\logs\backend.log"
& $nssm set hbcn-backend AppStderr "C:\hbcn\logs\backend.err.log"
& $nssm set hbcn-backend Start SERVICE_AUTO_START

# worker（形态 B）
& $nssm install hbcn-worker "C:\hbcn\HBCN-AI-Campaign-Team8\code\backend\.venv\Scripts\python.exe" "-m app.execution.worker"
& $nssm set hbcn-worker AppDirectory "C:\hbcn\HBCN-AI-Campaign-Team8\code\backend"
& $nssm set hbcn-worker Start SERVICE_AUTO_START

# rag
& $nssm install hbcn-rag "C:\hbcn\HBCN-AI-Campaign-Team8\code\rag-service\.venv\Scripts\python.exe" "-m uvicorn app.main:app --host 127.0.0.1 --port 8011 --workers 1"
& $nssm set hbcn-rag AppDirectory "C:\hbcn\HBCN-AI-Campaign-Team8\code\rag-service"
& $nssm set hbcn-rag Start SERVICE_AUTO_START

# ocr（需要两个环境变量）
& $nssm install ocr-service "C:\hbcn\HBCN-AI-Campaign-Team8\code\ocr_service\.venv\Scripts\python.exe" "-m uvicorn main:app --host 127.0.0.1 --port 7888"
& $nssm set ocr-service AppDirectory "C:\hbcn\HBCN-AI-Campaign-Team8\code\ocr_service"
& $nssm set ocr-service AppEnvironmentExtra "PADDLE_PDX_MODEL_SOURCE=BOS" "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True"
& $nssm set ocr-service Start SERVICE_AUTO_START

# runtime（先确认 bun 的真实路径：Get-Command bun）
& $nssm install hbcn-runtime "C:\Users\<你的账号>\.bun\bin\bun.exe" "run src/index.ts"
& $nssm set hbcn-runtime AppDirectory "C:\hbcn\HBCN-AI-Campaign-Team8\code\assistant-runtime"
& $nssm set hbcn-runtime Start SERVICE_AUTO_START
# 没有全局 bun 时，把第一行换成 npx.cmd + 参数 "bun run src/index.ts"
#   注意：Windows 服务以 SYSTEM 运行，npx 需要能找到 node；不确定就用全局 bun。
```

启动与查看：

```powershell
foreach ($s in 'ocr-service','hbcn-rag','hbcn-runtime','hbcn-backend','hbcn-worker') { & $nssm start $s }
Get-Service hbcn-*, ocr-service | Format-Table Name, Status
Get-Content C:\hbcn\logs\backend.err.log -Tail 40
```

停止：`& $nssm stop <服务名>`；卸载：`& $nssm remove <服务名> confirm`。

> 顺序要求：先 `ocr-service`、`hbcn-rag`、`hbcn-runtime`，再 `hbcn-backend`、`hbcn-worker`。NSSM 不会自动处理依赖，机器重启后建议用 `Set-Service hbcn-backend -StartupType Automatic` 并把依赖服务也设成自动启动，或写一条启动后等待脚本（这里不展开）。

### Step 8　前端正式托管（不用 vite dev 时）

- **nginx for Windows**：下载 nginx/Windows 版，把 §3 Step 16 的 server 块放进 `conf/nginx.conf`（`root` 改成 `C:/hbcn/dist`，路径用正斜杠），`start nginx` 启动，`nginx -s reload` 重载。
- **IIS**：需要 URL Rewrite（SPA 回退到 `index.html`）+ `requestLimits maxAllowedContentLength`（≈200MB）+ 拉长代理超时。

### Step 9　防火墙

```powershell
New-NetFirewallRule -DisplayName "HBCN HTTP" -Direction Inbound -Protocol TCP -LocalPort 80,443 -Action Allow
```

**7888 / 8000 / 8011 / 8090 不要对公网放行**；跨机访问只放内网网段。

### Step 10　停止全部（多终端模式）

在各自终端按 `Ctrl+C`。若某个进程没退干净：

```powershell
Get-NetTCPConnection -LocalPort 8000,8011,8090,7888,5173 -State Listen |
  ForEach-Object { taskkill /PID $_.OwningProcess /T /F }
```

---

## 5. 两个平台的差异对照

| 维度 | Linux | Windows |
|---|---|---|
| 进程托管 | systemd（`hbcn-backend`/`hbcn-worker`/`hbcn-rag`/`hbcn-assistant-runtime`/`ocr-service`） | 多终端（演示）或 NSSM 服务（正式） |
| 配置位置 | `/etc/hbcn/*.env` + `EnvironmentFile=` | 各服务目录下的 `.env`（相对 CWD） |
| 解释器 | `.venv/bin/python` | `.venv\Scripts\python.exe` |
| 静态前端 | nginx 直接托管 | nginx for Windows / IIS |
| Bun | `/usr/local/bin/bun` | `bun.exe` 或 `npx bun` |
| 文件权限 | `chown` + 令牌文件 0640 | 目录 ACL，令牌文件只给服务账号读 |
| 路径 | `/opt/hbcn/current` | `C:\hbcn`（无空格、无中文） |

---

## 6. 换环境：配置文件修改清单

### 6.1 一句话结论

**服务端只改 5 个配置文件 + 1 个构建命令**，前端源码和后端代码都不用动：

| # | 文件 | 改什么 |
|---|---|---|
| 1 | `/etc/hbcn/backend.env`（Windows：`code\backend\.env`） | 数据库、OCR 地址、两个下游地址与令牌 |
| 2 | `/etc/hbcn/runtime.env`（Windows：`code\assistant-runtime\.env`） | 模型端点/Key、runtime 令牌、RAG 地址与令牌 |
| 3 | `/etc/hbcn/rag.env`（Windows：`code\rag-service\.env`） | 数据库、Embedding 端点/Key、runtime 地址与令牌、原件目录 |
| 4 | `/etc/hbcn/rag-db.resource` | PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD |
| 5 | nginx 站点配置 | 域名、backend 端口、静态目录、上传体积 |
| 6 | 前端**构建命令** | `npm run build` ↔ `npm run build:trial`（决定 base 路径） |

`vite.config.ts`、`src/api.ts`、后端代码**不需要动**。

### 6.2 分场景逐项

**场景 A：只换主机 / 域名（组件与端口不变）**

| 改哪里 | 变量 | 从 → 到 |
|---|---|---|
| nginx | `server_name` | 旧域名 → 新域名 |
| nginx | 证书 | `certbot --nginx -d <新域名>` 重签 |
| backend.env | `OCR_BASE_URL` / `RAG_BASE_URL` / `ASSISTANT_RUNTIME_URL` | 同机则不变；跨机改内网地址 |
| 前端 | 无需重新构建 | 生产只请求同源 `/api` |

**场景 B：SQLite ↔ PostgreSQL（或换库/换 schema）**

| 改哪里 | 变量 | 说明 |
|---|---|---|
| backend.env | `DATABASE_URL` | `sqlite:///./loan_review.db` ↔ `postgresql+psycopg2://...` |
| backend.env | `BUSINESS_EXECUTION_MODE` | `isolated_test` ↔ `postgres`（**必须同步**） |
| backend.env | `BUSINESS_DATABASE_SCHEMA` | 切 PG 时必填，非 public、不以 `hbcn_rag`/`rag_`/`pg_` 开头 |
| backend.env | `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 账号上限 30 → 5 + 5 |
| backend.env | `BUSINESS_WORKER_CONCURRENCY` | worker 并发，默认 2 |
| rag.env | `RAG_ENGINE` / `RAG_DATABASE_*` / `RAG_POSTGRES_SSLMODE` | `postgres`；RDS 不支持 TLS 时 `disable` 需书面确认 |
| 动作 | `python -m app.execution.migrate` | 切 PG **必须**先跑 |
| 动作 | 起 worker | 切 PG **必须**；回退 SQLite 时停掉 |
| 动作 | 搬数据 | `--sqlite-source=<旧库>` 或隔离环境导入，不要双写 |

验证：上传一份材料 → 任务真的落库（PG 模式下 worker 日志有消费记录；没起 worker 会一直排队）。

**场景 C：换模型端点 / Key（百炼 workspace 置换）**

| 改哪里 | 变量 | 说明 |
|---|---|---|
| runtime.env | `AI_BASE_URL`、`AI_API_KEY` | 生成模型主通道 |
| runtime.env | `AI_MODEL` | 只能在白名单内改，写错型号 fail-closed |
| rag.env | `BAILIAN_BASE_URL`、`BAILIAN_API_KEY`、`EMBEDDING_MODEL`、`EMBEDDING_DIMENSIONS` | 换 Embedding 模型 → 新表重新导入 |
| backend.env | `PARSER_VISION_BASE_URL`、`PARSER_VISION_API_KEY`、`PARSER_VISION_MODEL` | 视觉核验另一路；`deepseek-v4.1-flash` 不是多模态，不能顶替 |
| backend.env | `BUSINESS_REVIEW_JEV_BASE_URL`、`BUSINESS_REVIEW_JEV_API_KEY` | C1 的 JEV 通道 |
| backend.env | `BUSINESS_REVIEW_LLM_BASE_URL` | 留空 = C1 走 runtime（推荐）；填了才直连 |

验证：`/readyz` 返回 `configured:true`，再触发一次真实 C1（规则 FAIL 的单据）看有无模型回执。

**场景 D：换 OCR 形态**

| 形态 | backend.env | 附带要求 |
|---|---|---|
| 本机 Paddle | `OCR_BASE_URL=http://127.0.0.1:7888`、`PARSER_OCR_PROVIDER=paddle` | ocr 服务要起 |
| 远端 OCR 网关 | `PARSER_OCR_BASE_URL=http://<网关>` | 直连是 `/analyze`，网关是 `/ocr/analyze`，路径写错是 404 而不是"服务不可用" |
| TextIn xParse | `PARSER_OCR_PROVIDER=textin`、`TEXTIN_APP_ID`、`TEXTIN_SECRET_CODE`、`PARSER_TEXTIN_UPLOAD_AUTHORIZED=true` | 外发是独立的数据处理授权，未批准就保持 false |
| RAG 入库 OCR | `rag.env` 的 `OCR_BASE_URL` + `OCR_ENDPOINT_PATH` | 不用就留空，只处理文本型 PDF |

**场景 E：根路径 ↔ 子路径（`/` ↔ `/trial/`）**

| 改哪里 | 怎么改 | 注意 |
|---|---|---|
| 构建 | `npm run build` ↔ `npm run build:trial` | base 同时影响路由、资源路径、登录态 storage key |
| nginx | 子路径要 `alias` + `try_files ... /trial/index.html` | SPA 回退要指到子路径的 index.html |
| `HBCN_API_TARGET` | 不用改 | 只影响 dev 代理 |
| 缓存 | 入口 HTML `no-cache`，`/assets/` 长缓存 | location 级 `add_header` 会覆盖 server 级 |

**场景 F：单机 → 多机拆分**

```
[入口机] nginx(80/443) + 前端 dist
    └── 内网 → backend:8000（+ worker，同库同 schema）
                ├── rag:8011
                ├── runtime:8090
                └── ocr:7888
```

| 改哪里 | 新值 |
|---|---|
| backend.env | `OCR_BASE_URL`、`RAG_BASE_URL`、`ASSISTANT_RUNTIME_URL` 改成对应主机内网地址 |
| rag.env | `ASSISTANT_RUNTIME_URL` 指向 runtime 主机；`RAG_DATA_DIR` 用本机持久盘 |
| runtime.env | `RAG_BASE_URL` 指向 rag 主机；`ASSISTANT_RUNTIME_HOST` 改成内网网卡地址 |
| 安全 | 8000/8011/8090/7888 只在内网安全组放行 |

三个令牌跨机仍然必须一致，别拆着拆着改成三份不同值。

### 6.3 数据与状态迁移清单（换机最容易漏）

| 内容 | 位置 | 方式 |
|---|---|---|
| 业务库 | PG schema / SQLite `loan_review.db` | 库级备份恢复，或 `migrate --sqlite-source` |
| 上传原件 | `backend/uploads/<batch>/` | `rsync -a`，保持目录权限 |
| 解析回执与缓存 | `backend/parser_data/` | `rsync -a`（丢了会重跑 OCR，产生费用） |
| RAG 原件 | `RAG_DATA_DIR` | `rsync -a` 保留 UUID 结构，前后生成 SHA-256 清单核对 |
| RAG 向量 | PG `hbcn_rag.chunks_v1` | 随库走，**不要只搬原件不搬向量** |
| 令牌/密钥 | `/etc/hbcn/*` | 安全渠道重建，**不要 scp 旧 .env**；历史暴露过的先轮换 |
| nginx 配置 | `/etc/nginx/sites-available/` | 手抄或纳入配置管理，注意临时目录属主 |

---

## 7. 验收清单（每个环境都要过）

| # | 检查项 | 通过标准 |
|---|---|---|
| 1 | 服务存活 | 5 个健康检查（含 runtime `/healthz`）全 200 |
| 2 | 就绪（实查依赖） | rag `/api/v1/ready` 通过；runtime `/readyz` `configured:true` |
| 3 | 鉴权与隔离 | 不带 token 访问 8011/8090 返回 401；公网访问 8000/8011/8090/7888 不可达 |
| 4 | 登录 | `operator/operator123`、`reviewer/reviewer123` 可登录，角色权限正确 |
| 5 | 上传 | 一次传多份真实 PDF 返回 run_id，**不是 500/413** |
| 6 | 解析 | 回执 completed，字段有值且有页码/坐标；缺坐标时页面显示"无法定位"而非假框 |
| 7 | 任务落库 | PG 模式下 worker 有消费记录，任务不停在排队 |
| 8 | C1 审核 | 规则 FAIL 的单据有真实模型回执，不是整片 `needs_review` |
| 9 | 助手 + RAG | 另一台电脑走域名登录，提问能带引用，引用可点回原文 |
| 10 | 原件预览 | 登录态下 `/uploads/<batch>/<file>` 可预览，未登录 401 |
| 11 | 重启持久化 | 全部服务重启后，上传件、向量、引用仍可读 |
| 12 | 版本一致 | `/api/meta` 版本号 = 发布记录里的 commit |

> 口径：单元测试通过 ≠ 真实材料流程通过。只有 5–9 项在目标环境用真实（或经批准脱敏的）材料走完，才算这个环境可用。

---

## 8. 已知坑（按踩中概率排序）

1. **上传大文件返回 500（不是 413）**
   `client_body_temp_path` 目录属主/权限不对，超缓冲的请求落临时文件失败 → `[crit] Permission denied` → 500。
   修复：`chown www-data:www-data /var/lib/hbcn-nginx/{body,proxy}`、`chmod 700`。
   验证：造一个 3MB 文件打上传接口，**应返回 401 而不是 500**。

2. **`textin` + `PARSER_TEXTIN_UPLOAD_AUTHORIZED=false` → 什么都解析不出来**
   fail-closed 设计：每页以 `TEXTIN_UPLOAD_NOT_AUTHORIZED` 停止，**不回退 Paddle**。二选一：授权范围内置 true，或改 `PARSER_OCR_PROVIDER=paddle` 且 `OCR_BASE_URL` 指向可达的 `/analyze`。

3. **`client_max_body_size` 默认 1m** → 多份 PDF 直接 413。给到 200m。

4. **PG 模式忘了起 worker** → 上传 202、"处理中"永不结束、日志无消费记录。SQLite 模式反过来：不需要 worker。

5. **启动即失败 `Business schema is not provisioned or search_path differs`**
   schema 没建 / 名字不合规（public、`hbcn_rag`、`rag_`、`pg_` 开头）/ 权限不足。
   报 `needs explicit migration`：没跑 `python -m app.execution.migrate`。

6. **助手"卡住"、前端 500 socket hang up**
   反代超时太短。`/api/` 要 `proxy_read_timeout 3600s` + `proxy_buffering off`；vite dev 代理是 900s。

7. **换版本后用户还看到旧页面**
   入口 HTML 必须 `no-cache`，`/assets/` 才能长缓存；子路径部署注意 `add_header` 覆盖。

8. **runtime 起不来**：`dist/index.js` 不存在（忘了 `bun run build`），或 `.opencode/skills` 没随版本部署。

9. **Paddle 首次启动慢/超时**：140MB 模型未预热，首个请求会等到超时。

10. **Windows 路径带空格或中文**：Paddle、bun 的历史踩坑点，统一 `C:\hbcn`。

---

## 9. 回滚步骤

1. 切回上一个版本目录：
   `sudo ln -sfn /opt/hbcn/releases/<旧版本> /opt/hbcn/current`
2. 重启后端相关服务：
   `sudo systemctl restart hbcn-backend hbcn-worker hbcn-rag hbcn-assistant-runtime`
3. 前端产物同步回退（dist 与后端版本要配套）：
   `sudo rm -rf /opt/hbcn/instance-a/dist/* && sudo cp -r /opt/hbcn/current/code/frontend/dist/. /opt/hbcn/instance-a/dist/`
4. Windows：`& $nssm restart <服务名>`，前端若走 nginx 则覆盖 `dist` 后 `nginx -s reload`。

原则：
- **不只切代码不切数据**：RAG 换了向量表/维度时，旧代码读新表会静默出错，必须连带配置与数据快照一起回。
- **不以删库作为回滚手段**。schema 里已有历史表（如 `hbcn_rag`），不得清理或覆盖。
- 发布前记录：commit、服务版本、Python/Node/Bun 版本、模型/Embedding/索引版本、配置备份路径。

---

## 10. 命令速查

| 目的 | Linux | Windows |
|---|---|---|
| 起全部 | `systemctl start ocr-service hbcn-rag hbcn-assistant-runtime hbcn-backend hbcn-worker` | 按 Step 5 逐个终端，或 `nssm start` |
| 停全部 | `systemctl stop <同上>` | `Ctrl+C` 或 `nssm stop` |
| 看日志 | `journalctl -u hbcn-backend -f` | `Get-Content .\logs\backend.err.log -Tail 50` |
| 改配置生效 | `systemctl restart <svc>` | 重启对应进程/服务 |
| 迁移库 | `python -m app.execution.migrate` | `.venv\Scripts\python.exe -m app.execution.migrate` |
| 初始化账号 | `python -m app.seed` | `.venv\Scripts\python.exe -m app.seed` |
| 构建前端 | `npm run build` / `build:trial` | 同左 |
| 探活 | `curl 127.0.0.1:8000/api/health` | `curl.exe 127.0.0.1:8000/api/health` |
