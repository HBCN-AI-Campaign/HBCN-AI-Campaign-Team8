# develop HTTP 上传兼容修复发布准备

状态：**已于2026-10-29 18:10:46北京时间部署，18:11:32完成电脑侧公网核验。** 前端新SHA `11d6888f3298cf218c4891f5b9ee1f9818937bdd`，后端/worker/runtime保留`ebe7c19dd383fb977ddfc6cd499775718de91b05`，RAG保留`d73acf32d36457b3a39e4707b4394f1abdf00180`。用户本轮明确授权快速修复、dev同步并部署develop；main/preview不在范围内。前端修复及HTTP/localhost隔离Playwright、重试测试和dev提交由架构师会话负责；本部署会话不修改业务修复代码、不提交或推送。

根因由架构师本地复现：普通HTTP域名下`crypto.randomUUID`不可用，CreateTaskView在发送上传POST之前失败；localhost正常。此前只读调查的“无上传POST完成记录、任务/执行请求/上传文件均0”与此一致，不是worker/OCR故障。

## 更新路径

1. 等架构师明确给出新完整SHA并确认推送；之后实时核对`origin/dev`。从独立Git clone的固定对象打包，不能打包本地混有其他修改的lfc目录。
2. 核对现运行`ebe7c19dd383fb977ddfc6cd499775718de91b05`；新旧生产源文件差异只允许`code/frontend/src/views/CreateTaskView.tsx`及新增`code/frontend/src/parsing/uploadId.ts`。后端、worker、SDK/runtime、RAG、依赖锁文件必须一致；超出范围即停止核对，不套用仅前端发布。
3. 新SHA建立独立release。复制同环境旧前端依赖后仅运行前端TS/Vite构建，不重新pip/npm安装、不迁移数据库。后端venv与runtime产物引用同一develop原release，明确登记依赖，不借用acceptance或preview依赖。
4. 保留现有服务配置和固定工作目录，前端产物使用原静态服务所需的目录/文件模式；仅新产物为0755/0644，不改现有私有目录或业务权限。保留上一版带hash的静态资源，兼容切换前已打开的页面。
5. 切换前再次实时核dev，记录旧current、旧release.json、各组件实际SHA、配置hash及各站点服务PID/NRestarts。原子切换develop current，只改变静态入口，不重启API/worker/runtime/RAG、不reload Nginx。
6. release.json的顶层commit/frontend记新SHA，backend/worker/runtime仍如实保留ebe7c19，RAG保留d73acf3；不能宣称其他组件重发了新SHA。只更新infrastructure.json的develop发布记录，不改应用配置或其他环境条目。
7. 核验首页、health、release.json、新JS/CSS/mjs及MIME/hash，确认配置hash及所有站点PID不变。上传及OCR/模型不由本会话触发，交架构师只协调一次真实上传。

## 机制与恢复

部署工具：[update-develop-frontend.py](../../deploy/dual-env/update-develop-frontend.py)。已做本地Python AST语法检查，并实际执行远端stage/switch；Linux前端TS/Vite构建通过。package SHA256 `c1a0c8ceed222edbedca37520e149316430e1dd620f4250bc11b57113a1d55d8`，317份源文件hash重新核验一致。

云端恢复点：`/var/backups/hbcn-develop/<UTC>-frontend-<新SHA>/recovery.json`，保留旧release和旧静态产物。仅静态切换后的健康检查失败时恢复旧current，不回退数据库、不恢复旧SQLite。本次不改业务库，现有PG及所有新增事实均原样保留。旧`ebe7c19`release同时是本轮依赖来源，后续不能当作无用旧版本删除。

现有首次迁移脚本`activate-develop-persistent.py`不可重跑：其假设旧版本为d73acf3、业务库仍需SQLite→PG迁移且worker不存在，与当前状态不符。

本地编排器：`C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/develop-publish-20261029/run-frontend-update.py`。实际stage/switch两次实时dev回执均与新SHA一致；收到明确推送确认后执行，没有fetch或修改共享索引。

## 实际发布与核验

- 云端current：`/opt/hbcn/develop/releases/11d6888f3298cf218c4891f5b9ee1f9818937bdd`。
- 恢复点：`/var/backups/hbcn-develop/20261029T100954Z-frontend-11d6888f3298cf218c4891f5b9ee1f9818937bdd/`。旧ebe7c19目录保留，venv/runtime依赖仍引用它，不能删除。
- 云端与电脑公网：首页、`/api/health`、`/release.json`、新JS、CSS及PDF worker mjs均200；静态字节hash与产物一致，JS/mjs为application/javascript，CSS为text/css，模块保留nosniff。runtime/RAG就绪均200。
- 新主JS：`/assets/index-DoeWrvx2.js`，SHA256 `b3a02b18212cc5b0ee44c7db0324a6b2e1ad04106129b27cdbb48c39718c49f2`。首页SHA256 `86a6b5b321317de81b131a4787d99cce92d4107b0f3cb44b6f301a4f19b0f6b9`。
- API/worker/runtime/RAG PID仍为223437/223444/223427/206426，NRestarts均0；应用配置、正常账号文件、systemd与Nginx站点配置hash一致。没有重启或Nginx reload；acceptance四服务、preview及Nginx主进程PID也保持。
- 本部署会话上传0次、OCR/模型0次、数据库迁移0次、pip/npm依赖安装0次。真实上传由架构师协调一次，尚未执行，不将本地拦截测试或健康检查当成云端上传通过。
- ready与脱敏证据：[ready.json](evidence/develop-http-fix-20261029/ready.json)、[云端核验](evidence/develop-http-fix-20261029/http-fix-cloud-verification.json)、[公网核验](evidence/develop-http-fix-20261029/http-fix-public-verification.json)。

入口：[develop](http://develop.101.201.232.81.sslip.io)。旧页面需要刷新以载入新主JS；当前已具备交还架构师协调单次真实上传的条件，完整业务验收仍未通过。
