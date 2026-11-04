# Ubuntu 部署说明（两套业务实例 + nginx 反代）

> **当前develop已发布（2026-10-29 02:24）**：实际使用同模板systemd双环境设施，develop运行dev@d73acf3，preview尚未发布。请读[本次完整发布及后续更新说明](../../docs/integration/develop首版部署与后续更新-20261029.md)。下方包括“业务代码尚未发布”的01:36文字均为早期历史状态；本目录旧nohup脚本不适用于现站。

> **现行云端入口（2026-10-29 01:36）**：用户已授权替换旧入口，已落地 `dev → develop`、`main → preview` 的同模板双域名基础设施。旧trial已下线但数据保留；后续请以[双环境设施说明](../dual-env/README.md)为入口，不运行本目录旧脚本来恢复或覆盖现站。业务代码尚未发布。

> **适用范围提醒（2026-10-29）**：这里是双域名8001/8002、nohup/PID的通用模板，不是现有汇丰 `/trial/` 的启动方式。升级已有试用站请先读[完整部署说明与实查证据](../../docs/integration/dev到汇丰云部署说明-20261029.md)，不要直接执行本目录脚本、默认账号初始化或删除现用数据库。

## 架构

```
                    ┌─────────────────────────────────┐
  用户浏览器 ──────▶ │  nginx (80)                     │
                    │   ├─ app-a.example.com  → 实例A  │
                    │   └─ app-b.example.com  → 实例B  │
                    └─────────────────────────────────┘
                              │反向代理 /api /pdf /uploads
              ┌───────────────┴───────────────┐
              ▼                               ▼
   实例 A  backend :8001             实例 B  backend :8002
   (测试)  SQLite: instance-A.db      (生产)  SQLite: instance-B.db
              │                               │
  前端静态 /opt/hbcn/instance-a/dist  前端静态 /opt/hbcn/instance-b/dist
```

- **两套完整业务实例**：各自独立的 backend 进程 + 独立 SQLite 库 + 独立前端静态目录。
- **前端**：`npm run build` 产出 `dist/`，由 nginx 直接托管（不走 Vite dev server）。
- **进程管理**：nohup + PID 文件（裸脚本，非 systemd）。
- **nginx**：两个 server 块按域名区分，`/api`、`/pdf`、`/uploads` 反代到对应 backend。

## 目录约定

| 路径 | 说明 |
|---|---|
| `/opt/hbcn/instance-a/dist` | 实例 A 前端静态文件 |
| `/opt/hbcn/instance-b/dist` | 实例 B 前端静态文件 |
| `/opt/hbcn/db/instance-A.db` | 实例 A SQLite 库 |
| `/opt/hbcn/db/instance-B.db` | 实例 B SQLite 库 |
| `/opt/hbcn/logs/` | backend 日志 |
| `/opt/hbcn/run/` | PID 文件 |

> 所有路径可通过环境变量 `INSTALL_BASE` 覆盖（默认 `/opt/hbcn`）。

## 部署步骤

### 1. 上传代码到服务器

```bash
# 在服务器上克隆（或 scp 上传），假设放在 /srv/hbcn
cd /srv
git clone <仓库地址> hbcn
cd hbcn/deploy/ubuntu
```

### 2. 安装依赖（需 root）

```bash
sudo bash deploy.sh install
```

会创建 backend 虚拟环境、安装 Python 依赖、`npm ci` 安装前端依赖。

### 3. 构建前端并部署静态文件（需 root）

```bash
sudo bash deploy.sh build
```

### 4. 启动两套 backend

```bash
bash deploy.sh start
bash deploy.sh status
```

### 5. 生成并启用 nginx 配置

```bash
# 生成配置到 deploy/ubuntu/nginx/
bash deploy.sh nginx-config

# 指定域名重新生成
DOMAIN_A=test.hbcn.com DOMAIN_B=prod.hbcn.com bash deploy.sh nginx-config

# 启用（需 root）
sudo cp nginx/hbcn-instance-*.conf /etc/nginx/sites-available/
sudo ln -s /etc/nginx/sites-available/hbcn-instance-A.conf /etc/nginx/sites-enabled/
sudo ln -s /etc/nginx/sites-available/hbcn-instance-B.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

### 6. 验证

```bash
# 本机直连 backend
curl http://127.0.0.1:8001/api/health
curl http://127.0.0.1:8002/api/health

# 经 nginx（域名解析后）
curl http://app-a.example.com/api/health
```

## 常用命令

```bash
bash deploy.sh start     # 启动
bash deploy.sh stop      # 停止
bash deploy.sh restart   # 重启
bash deploy.sh status    # 状态
```

## 默认账号（每个实例独立）

| 用户名 | 密码 | 角色 |
|---|---|---|
| operator | operator123 | 业务经办人 |
| reviewer | reviewer123 | 审核人员 |

## 注意事项

1. **两套实例代码相同、数据独立**：通过 `DATABASE_URL` 环境变量指向各自的 SQLite 文件隔离。
2. **首次启动自动 seed**：脚本启动后会对空库执行 `app.seed`，灌入默认账号和样本任务。
3. **改表结构需删库重建**：`create_all` 不修改已存在的表。重置单实例：
   ```bash
   sudo rm /opt/hbcn/db/instance-A.db && bash deploy.sh restart
   ```
4. **生产建议切 PostgreSQL**：把 `DATABASE_URL` 改为 `postgresql+psycopg2://...`（见 backend README）。
5. **HTTPS**：本脚本只给 http 80 示例，生产需配合 certbot 或已有证书加 443 配置。
6. **可选服务**：ocr_service / rag-service / assistant-runtime 如需部署，需另外配置 `.env`（依赖外部密钥），不在本脚本范围。

## 附：nginx 配置要点

- `location /` 用 `try_files $uri $uri/ /index.html;` 支持 React Router 前端路由回退。
- `location /api/` 关闭 `proxy_buffering` 并设长 `proxy_read_timeout`，支持助手 SSE 流式响应。
- `/pdf`、`/uploads` 单独反代，用于 PDF 原件预览。
- `/assets/` 加缓存头，静态资源走浏览器缓存。
