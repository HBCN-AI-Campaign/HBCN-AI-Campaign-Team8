# 业务后端

FastAPI业务API负责鉴权、任务和材料、解析编排、规则与助手接线。正常执行仅支持PostgreSQL和显式非public业务schema；SQLite只用于隔离测试。

从仓库根目录按[唯一复现与启动指南](../启动方法.md)配置环境。后端必须通过`requirements-assistant.txt`安装，因为它包含Alembic和本地`../assistant-sdk`依赖。迁移运行`python -m app.execution.migrate`；助手数据迁移单独使用`assistant-alembic.ini`。API和`python -m app.execution.worker`必须指向相同配置，worker是持久队列消费者，单独启动。

本地新空数据库可选择运行`python -m app.seed`创建开发角色账号；该命令不创建业务任务。禁止在已有环境重置或覆盖数据。应用启动检查业务schema，不替代迁移。

不要使用历史README中的SQLite快速开始、旧端口/默认密码或旧Ubuntu一键脚本来代表当前正常部署。
