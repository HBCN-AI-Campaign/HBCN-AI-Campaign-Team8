# 跨境通途

跨境通途是一套跨境融资材料审核应用。经办人可以上传担保文件和配套材料，逐项查看提取结果，点击证据返回原文，再把本轮问题和补件要求交给独立复核人。案件助手可以协助查找材料和解释待办，字段采纳、提交和复核由具备相应权限的人员完成。

公开版提供三种审核配置。公司担保核对保证书、公司决议、登记材料和法律意见。个人担保按人核对保证书、本票和授权书。公司＋个人混合担保共用授信函，各担保人的材料、证据和结论分别记录。

## 从哪里读起

| 想了解的功能 | 源码入口 |
| --- | --- |
| 经办人和复核人如何操作同一宗案件 | [Web 页面](apps/web/src/pages/) · [API 入口](apps/api/src/application.ts) |
| 文件如何解析，提取结果如何关联原文 | [文档解析](packages/server/src/document/) · [证据与字段提取](packages/server/src/modules/documents/) |
| 如何核对不同文件，生成问题清单并复核 | [审核逻辑](packages/server/src/modules/review/) · [独立复核](packages/server/src/modules/review-checker/) · [审核结果](packages/server/src/modules/review-delivery/) |
| 案件助手如何在权限范围内取得原文依据 | [Agent 实现](packages/server/src/agents/) · [MCP 与 A2A](packages/server/src/protocols/) |
| 后台任务如何执行，案件状态如何保存 | [Worker 入口](apps/worker/src/application.ts) · [工作流](packages/workflows/src/) · [数据库迁移](packages/server/src/infrastructure/database/migrations/) |

## 安装、测试与构建

在仓库根目录执行。项目使用 Node.js 24.19.0 和 pnpm 10.28.0。先将这两个版本加入 PATH。

```sh
export P0_NODE_BIN="$(command -v node)"
scripts/node24.sh --pnpm install --frozen-lockfile
scripts/node24.sh --pnpm test
scripts/node24.sh --pnpm typecheck
scripts/node24.sh --pnpm check:boundaries
scripts/node24.sh --pnpm build
```

测试覆盖审核清单的证据归属、案件助手的委派和取证、前端加载与请求日志等行为。上述检查可以在没有模型密钥、数据库和客户材料的环境中执行。

## 启动本地应用

仓库内的数据库启动脚本使用 Apple Silicon macOS 的 Homebrew 路径。先准备 PostgreSQL 18.6 和 Redis 8.10.1。规则校验和试跑使用 OPA 1.21.1。

```sh
scripts/node24.sh --pnpm env:p1:init
scripts/node24.sh --pnpm env:p1:start
scripts/node24.sh --pnpm env:p1:doctor
scripts/node24.sh --pnpm db:p1:migrate
scripts/node24.sh --pnpm db:p1:bootstrap local.admin "本地管理员" .local/p1/bootstrap-admin.json
```

首次初始化会生成私有配置 `.env.p1.local`。将本机 OPA 可执行文件的绝对路径填入其中的 `P3_OPA_BINARY` 配置项（可自行新增）。首次创建管理员后，从本机的 `.local/p1/bootstrap-admin.json` 读取临时密码。以下三个命令分别在三个终端执行，每个终端都要先设置上文的 `P0_NODE_BIN`。

| 进程 | 命令 |
| --- | --- |
| API | `scripts/node24.sh --pnpm dev:team:api` |
| Worker | `scripts/node24.sh --pnpm dev:team:worker` |
| Web | `scripts/node24.sh --pnpm dev:web` |

打开 [本地工作台](http://127.0.0.1:5173/cases) 并登录。API 就绪时，[健康检查](http://127.0.0.1:3001/api/health/ready) 返回 `status=ready`。结束后先在三个终端按 Ctrl+C，再运行 `scripts/node24.sh --pnpm env:p1:stop`。

材料上传需要自备 OSS 存储与上传权限。OCR、模型提取和助手对话按需配置服务端点、凭据和调用额度。可在 [文档处理配置](infra/app/p2.env.example) 和 [助手与审核配置](infra/app/p3.env.example) 中查到对应的开关。

源码基于 2026 年 11 月 23 日的开发版本 `ac61d7e3a`。公开版使用独立的 Git 历史，云模型地址由运行方配置。
