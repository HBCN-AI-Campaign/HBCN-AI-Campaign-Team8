# 个人 PostgreSQL 与助手验收账号（2026-10-31）

## 本轮结果与范围

北京时间 2026-10-31 03:45–03:47 已完成：个人库备份、在该库启用 vector 扩展、两个普通 reviewer 验收账号及登录校验。主工作区 lfc / HEAD b092f2f45b464ace40270b12f43fa437341f0f79；工作区仍有其他模块未提交实现，本轮不修改源码、配置或进程。

先读《AI助手本地落地规划与验收-20261031.md》《RAG模块实施记录.md》、共享资源指南及会议总结。授权仅限既有 ECS 回环 15432 的 hbcn_dev_liufancong；没有访问 team08/RDS、其他成员数据库，没有启停服务、部署代码或执行真实 OCR/模型/检索。正常验收账号不属于演示业务数据；本轮不造客户、任务或单据。

## 目标与扩展证据

- 通过现有本机 127.0.0.1:15432 SSH 隧道，个人角色实际查询确认：
  - current_database / current_user 均为 hbcn_dev_liufancong；
  - 业务 schema 为 hbcn_business_dev；服务端端口 15432；
  - PostgreSQL 16.15，个人角色无 superuser / CREATEDB / CREATEROLE。
- 此库原来没有 vector。备份确认后，通过本机已有受控 SSH 通道、postgres 管理角色连接 **该库**执行：
  - 开启事务，lock_timeout=5s、statement_timeout=30s；
  - DO 校验 current_database 和 current_setting('port')；
  - CREATE EXTENSION IF NOT EXISTS vector；
  - COMMIT。
- 扩展结果：vector **0.6.0**，安装 schema **public**。没有修改既有 public 表；业务/public 表名称清单前后相同。扩展自身新增类型/函数/运算符属于本次明确授权的动作。
- 个人普通角色只读事务复查：public schema USAGE=true，public.vector 类型 USAGE=true；SELECT '[1,2,3]'::public.vector(3)::text 返回 [1,2,3]，transaction_read_only=on。
- Nginx、postgresql@16-main 及 develop/preview 八个服务的 MainPID/ActiveState 前后完全相同，均 active。没有操作旧8090、新8091、5173、8001或个人RAG进程。

## 扩展前备份

服务器私有文件：

/var/lib/hbcn-dev-pg-deploy/backups/20261030T194538Z-hbcn_dev_liufancong-before-assistant-vector.dump

- UTC 2026-10-30 19:45:38，即北京时间 2026-10-31 03:45:38。
- 仅 pg_dump --format=custom hbcn_dev_liufancong，268201 字节，权限 0600、root 私有。
- SHA256：28ce58c934c1c05a17bee733b18392d239b06fa868602bd1fed62134767d847d。
- pg_restore --list 成功，263 条 TOC，包含 hbcn_business_dev.users；仅验证归档目录可读，**本轮未做恢复演练**。
- 备份为整个个人数据库的一致性快照，但不覆盖文件原件，且服务器同盘备份不抵御整机丢失。现在有其他会话继续验收写入，不能直接覆盖恢复此备份，也不应直接 DROP EXTENSION CASCADE。
- 两次前置校验尝试也生成了独立备份后停止：一次 pg_restore 以 postgres 身份读取 root 0600 文件而失败，一次误要求不含 --create 归档必须有 DATABASE TOC 而拒绝。均在 DDL 前停止，未绕过校验；最终改用 root 只读列表并确认实际 users TOC 后才执行扩展。最早目标校验使用 Unix socket 的 inet_server_port 返回 NULL，亦在备份/DDL前停止；改用 current_setting('port') 精确校验。保留这些备份，不为清理而删除文件。

## 两个正常验收账号

事前仅查到 operator(id=1) 和 reviewer(id=2)，没有现成专用第二/未邀请 reviewer。只向个人库 hbcn_business_dev.users 插入以下两行，密码随机生成后使用项目相同 bcrypt 算法哈希保存；未重置既有账号密码、未扩管理员权限。

| 用途 | username | id | 显示名 | 应用角色 |
| --- | --- | --- | --- | --- |
| 第二参与者 | qa_collaborator_20261031 | 3 | 验收专用·协作参与者 | reviewer |
| 未邀请者 | qa_uninvited_20261031 | 4 | 验收专用·未邀请者 | reviewer |

两账号均 active，仅普通 reviewer。用途标签不自动赋予或撤销会话成员权限；QA 应由会话所有者邀请第二账号，保持未邀请账号在该会话之外，再验移除后的拒绝行为。不要将这两人宣称为真实员工或在线专家。

## 凭证与非敏感字段结构

仅受控本机文件（不要提交Git、截图或输出密码）：

C:/Users/28462/AppData/Local/HBCN/dev-pg-20261030/assistant-acceptance-20261031/qa-reviewer-accounts.json

实际 icacls 核对：仅当前用户 CLEVER\28462 与 SYSTEM 完全控制，目录禁用继承，文件只继承此受限目录。账号文件字段为：

- usage, database, schema, login_url；
- accounts[]：purpose, id, username, display_name, role, is_active, password。

password 为随机凭据，QA/前端只在本机读取使用，禁止日志回显。文件不含 PG 管理员口令或服务 Token。本次数据库提交前先写受限文件，避免账号创建后丢失密码；本轮没有修改共享 .env。

## 已验与待验

已通过两个账号分别调用本地前端代理 POST /api/auth/login 和 GET /api/auth/me；各四个请求均 HTTP 200，角色均 reviewer。访问令牌仅留进程内，未保存或输出。不操作浏览器，不发聊天、不邀请成员、不上传材料、不触发真实检索或模型。

待 QA 验收：邀请/成员删除/未邀请访问控制、专家目录标签、消息持久化和双身份交互；个人 RAG 启动、namespace 隔离、上传及模型链路由原负责人继续，本报告不代称这些业务已通过。

## 证据与本轮写入

本机受限目录 C:/Users/28462/AppData/Local/HBCN/dev-pg-20261030/assistant-acceptance-20261031/：

- infrastructure-evidence.json：目标身份、归档hash/TOC/大小、扩展前后及受保护服务PID；
- personal-role-vector-check.json：个人角色只读扩展/类型权限；
- account-evidence.json：脱敏账号、登录HTTP状态；
- qa-reviewer-accounts.json：含随机密码，私有；
- enable-vector.py、create-qa-accounts.py：本轮私有实施脚本。

另写本报告；服务器仅新增上述个人库备份文件、vector扩展对象、两行users。未修改任何仓库源码、测试或共享配置，未commit/merge/push/deploy。

