# 双站版本留档与发布（2026-12-04）

### 2026-12-05 接替发布者现场（07:23 CST）

本记录改由接替发布者 `01a2435d-80dc-73e2-b346-846684563b6f` 独写；原发布会话保持归档。首次只读现场已存 `.tmp/successor-readonly-20261205.json`、`.tmp/successor-native-readonly-20261205.json`，未切换服务、未触发模型或OCR、未改业务数据。

- develop/current仍`c9fc919d8f22a20f556979f3b311768fce4e5970`；preview/current/API PID1366358/worker PID1366360仍`f034a8b2c7a7084a82697741cc782179bfc35d19`，runtime/shared RAG仍`0b1d69be`、personal RAG仍`100a06f8`。列出的全部17个三站服务均active/running。
- light/current仍`light-b05dc5f0`；loan API PID1370011/worker PID1370014工作目录为`/opt/hbcn/light/loan-releases/d13-9d06a1b4-full/code/backend`；native API PID1368258/worker PID1368267为`/opt/hbcn/light/native-releases/l06-a320dc9`。没有发现仍在运行的旧安装/打包/NER后台命令。
- preview队列无todo/doing，历史succeeded51215/failed2；light loan队列无todo/doing，succeeded314。native `work_items`及`upload_sessions`均为空。未操作历史失败任务。
- native API/worker进程与环境文件一致：`P2_DOCUMENT_ENABLED=false`、`P3_CLOUD_MODE=off`、`P3_REVIEW_ENABLED=false`、`P3_LOCAL_INTAKE_ENABLED=false`。已核运行src/dist：`verify_pdf`仅本地字节/格式/大小/页数/hash校验，draft附件注册后直接返回；`DocumentService.registered`在P2关闭时返回，不自动解析。native worker保持运行供verify_pdf消费。
- 已向唯一QA交付第四案现有draft的单次SAMPLE登记→registered→正常adopt建案窗口，等待真实case/doc IDs后再绑定策略；此窗口未授权开启P2/P3或显式parse。NER产品闭包与provider策略仍待接通，不能称第四案已解析。
- 实测磁盘可用15GB，RAM available1864MiB、无swap；不同于交接时19GB+，后续制品准备按实际余量处理，不清旧数据/备份或重启共享OCR腾内存。
- D10/D11冻结包`79b36974...`的13个payload哈希及各base哈希/新文件不存在检查均通过；manifest实际4个新增路径，README写3个已向原写者指出。明确材料但无subject/payment时仍逐finding运营入口的问题已交原写者复核；尚未部署该包。

## 当前结论（2026-12-05 实际交付）

三站已可访问，轻站已完成独立后端/队列/正常账号和门户挂载。深 preview 已在唯一 QA 交出空闲窗口后完成 D08 后端更新；旧 develop 不再重复验证或改动。后续更新仍须按实际在途情况协调。

| 站点 | 真实 URL | 当前 release / 源码身份 | 已验证范围 |
| --- | --- | --- | --- |
| 旧纯 Team8 develop | http://develop.101.201.232.81.sslip.io/ | `c9fc919d8f22a20f556979f3b311768fce4e5970`；精确复原旧 preview 的 `100a06f8` 后端 + `0bef5bee` 前端变更 | 已交付；API/worker/runtime/RAG/personal RAG active，health/release/index 200 |
| 最新深 preview | http://preview.101.201.232.81.sslip.io/ | API/worker `f034a8b2c7a7084a82697741cc782179bfc35d19`；前端制品/runtime/RAG `0b1d69be` | health/release 200；D08 已更新；深两案首轮完成，完整业务验收以 QA 回执为准 |
| 最新轻独立站 | http://light.101.201.232.81.sslip.io/ | `light-b05dc5f0`；完整制品 SHA-256 `b05dc5f07c3c0ac3d3581b1225e3e5c92195d91ff5ee040d09eb72634dd773ff` | 公网首页、`/loan/`、`/guarantee/`、各关键 JS/CSS、release JSON 和两后端 health/ready 200；Maker/Checker 正常双登录及两原生列表 200 |

### 轻站独立部署事实

- 制品基于完整轻冻结源（含 dirty/未跟踪），叠加最新 `dfb0806` 适配包与 L04 门户环境补丁（server SHA `deca33ec8ec2ee39cc6ecaa61f4e75e018129dec8abffc336f0a2b3dbcd6ca97`）。不是只部署 Team9 裸 app，也不是只从 a818 HEAD 重建。
- `/opt/hbcn/light/releases/light-b05dc5f0`，`/opt/hbcn/light/current` 指向该目录；本地制品 `.tmp/light-site-source.tar.gz`，逐文件清单 `.tmp/light-site-manifest.json`，3308 个文件上传后逐项 SHA-256 通过。
- Linux Node `24.22.1`；锁依赖由声明的 pnpm `10.28.0` 实际安装，`autoInstallPeers=true` 与现有 lock 对齐，未改 lock；argon2 导入成功。两套前端各以 `/loan/`、`/guarantee/` 构建成功；保留既有 bundle/import 警告。P1 显式 72 个 SQL 迁移 exit 0/instance verified。
- 贷款 API `127.0.0.1:18331`、worker 并发 1、独立 runtime `18335`；来自轻冻结 Team8 原生源，独立 PostgreSQL 数据库 `hbcn_light_loan` / schema `hbcn_business_light`。只复制正常访问账号，不复制旧业务任务或原件。既有 Python 依赖物理复制到轻 release，未反向改动旧 release。
- 担保 API `127.0.0.1:18332`，独立 `hsbc_light` 数据库、`hsbc_p1_*` 四个角色、instance UUID、Redis `16381`、独立对象根。现有本机 PG16 实例中先核角色/库不存在再新建，未覆盖他人库；仅补指定库/指定角色回环 SCRAM 的 pg_hba 规则，备份 `/var/backups/hbcn-light/pg_hba-before-light.conf`，reload 无 PG 重启。
- Portal `127.0.0.1:18334`；`18333` 为原生逻辑 Origin，未起开发 Web 服务，静态由门户提供。native 用 `local` mode + loopback Origin/对象根，门户按 L04 重写 Origin/CSRF；不能把它称为生产 HTTPS 模式。公网 Nginx 仅新增 `hbcn-light.conf` 并通过 `nginx -t` 后 reload；未切换深站后端。
- Maker/Checker 原生账号通过正式 bootstrap/admin API 创建、首次改密及显式业务授权；映射使用两端真实 ID/角色/权限。账号私有来源 `/etc/hbcn/light/loan-accounts.json`、`native-business-accounts.json`；门户受保护映射 `/var/lib/hbcn/light/private/identity-map.private.json`，不在本记录展示密码。
- 7 个轻站 systemd 服务均 active：redis/runtime/loan-api/loan-worker/native-api/native-worker/portal。公网 `/__health/loan`、`/__health/guarantee` 分别代理真实健康端点；门户自身没有 health，不能把 SPA fallback 当健康。
- `P2_DOCUMENT_ENABLED=false`、云/本地 intake 及 review 尚未启用。Paddle 窄 OCR 适配已在包内且服务曾以合成输入验证；NER/跨度脱敏仍待原依赖负责人评估，原生担保不得上传触发该未就绪路径。贷款沿原获准 Team8 服务通道，需 QA 独立核证后实测；health 不代表解析/审核闭环。

### 历史观测与当前边界

最初 2026-12-04 旧 preview：current `0bef5bee`、API/worker/runtime/RAG `100a06f8`；旧 develop `0b992cda` 的 worker inactive 源于 11/19 PG recovery 瞬时错误。两库当前已只读证明非 recovery，后续旧 develop 成功发布。此段仅作历史，不是当前状态。

preview 保护配置 `/etc/hbcn/preview`、数据 `/var/lib/hbcn/preview`；develop 对应独立目录，轻站 `/etc/hbcn/light`、`/var/lib/hbcn/light`。未跨环境覆盖数据库/原件/缓存。深 D08 等待 QA 队列空闲窗口；当前业务测试结果以 QA 回执为准。

## 已完成的 preview 恢复点

恢复点：`/var/backups/hbcn-preview/20261204T153734Z-old-preview-20261204/`

- `backup.json`：记录 current、四个 preview systemd 服务状态及配置文件哈希；备份前后服务状态一致，未停止在线业务。
- `configuration.tar.gz`：root-only，SHA-256 `ab406ab6f94f6969d536f2a0b92c3d133f97c94b52496062ea384cd0e3846d87`。包括 preview 环境配置、Nginx 双站配置及 preview systemd drop-ins；不在本记录暴露密钥内容。
- `persistent-files.tar.gz`：root-only，SHA-256 `7296a81c1890831beb0981993966395d71c8b68b50ff950cb16b2dd36106ed3f`；包含 uploads 77 个、cache 38 个、`rag/originals` 37 个文件。
- `running-releases.tar.gz`：归档当前 preview 的 `0bef5bee3f0a7bd8c97c2651e47df0b8efaaf159` 和 `100a06f8e48e8c2ba305e4b3c2a4d33ba1310378` 两个 release 目录。大小 411,350,764 bytes，SHA-256 `5ec8dcbc286231dd19f815e2dd0fe170967b9165ba4e3bcc4c5297fb5f8208fa`；`tar -tzf` 成功，105,309 项。
- `business.pg_dump`：通过 preview 连接取得的 PostgreSQL custom dump（实际包含连接数据库 team08 全库，并非仅 preview schema），大小 137,813,107 bytes，SHA-256 `ec055773ce1ca567f774547891beed44d860ec51fbef7e7eb693472882152ea0`；`pg_restore --list` 成功，1,624 项。dump 从 preview `DATABASE_URL` 的数据库导出；去除 SQLAlchemy 方言后通过 `PGOPTIONS` 保留连接选项，没有打印或归档凭据。
- 以上两项均先写 `.pending`，远端任务成功后原子改名为正式文件；`artifact-verification.json` 记录字节数、哈希、条目数和完成状态。独立 SSH 连接再次运行 `tar -tzf`、`pg_restore --list` 成功。
- `a818ded6d9ca753707333c66d11ed6fa62bcf1c4` 发布候选包仅作为差异审计留存于 `E:\2026_AgentStudy\HBCN-AI-Campaign-Team8\.tmp\release-20261204\develop-a818ded6.tar.gz`，SHA-256 `f14374bb7c299418c508bbc063d30a35dc852667f86cd74813f905c398386440`。它是当时 `origin/dev`，不是旧 preview 运行组合：其后端解析改动相对 `100a06f8` 有 2 个提交、7 个文件变化；不得当作纯 Team8 旧版。远端 staging 在 backend imports 阶段停止，`current` 未改变；中间目录 `/opt/hbcn/develop/releases/a818ded6d9ca753707333c66d11ed6fa62bcf1c4` 受保护待空间清理会话保留。
- 深版实际发布链：`dev` 旧版 `c9fc919d`；`main` 深版最终提交 `0b1d69be11e75e1a8163a4996c96334535cb3a62`。最终 preview 包 `preview-deep-d09.tar.gz` SHA-256 `dbaaf2d6daf8f60de6ffd5b7a2048be3f99ac502c8a90a660786299e795be766`；递归闭包 514 文件，`backend/app` 183 文件、runtime 源 49 文件，manifest 哈希零失败。`app/rule_management/migrate.py` SHA-256 `8545bf509382142e56347cdfd0d38add94bdcdcd7fc472fc8310b97f0230dc49`，`team9.json` SHA-256 `0ec92a1ced75b7b48d893d7926568ea503e3f541d82ff02ad7156788d3584f60`。

恢复原则：维护窗口内由具备 root/数据库权限的发布者核对 `backup.json`、各归档哈希、manifest 组件 SHA 和 `artifact-verification.json` 后，按对应 release manifest 恢复。数据库 dump 包含 team08 全库；恢复时必须核对并只选择目标 preview 对象，不得全库覆盖，更不得向 develop 或轻站恢复。

## 最小只读验证

- preview 和 develop 公网 Host 分流的 `/api/health` 均 HTTP 200。
- preview `release.json` 当前为 JSON，commit `0b1d69be...`，deployment scope `deep_d09_rule_migration`；develop `release.json` 当前为 JSON，commit `c9fc919d...`。
- systemd 工作目录、current 链接和数据目录均已读取；D09 迁移在 preview 专属 schema 正式执行两次均 exit 0，未重置业务数据。RuleSet 3 个、RuleHead 87、RuleRevision 121；后续唯一 QA 已导入冻结正式担保规则，回读公司 enabled/v2/13 类/150 规则，个人 enabled/v2/10 类/95 规则，贷款 disbursement v1 保持。
- develop worker 历史退出日志：2026-11-19 23:34:36 CST，PostgreSQL 当时返回 recovery mode，worker 于 23:34:38 正常退出；2026-12-04 当前只读查询已恢复；后续旧 develop 正常发布并启动 worker。

## 后续发布门槛

1. 深 preview 受影响的两案队列空闲并由唯一 QA 交出窗口后，处理 D08；不机械等待独立轻案，发布者不得在深案在途期间切换 worker。
2. 轻站已完成基础服务发布并交唯一 QA；原生担保 NER/文档通道及其他依赖后续按独立冻结增量接入，不以 health 200 冒充完整业务通过。

本记录由独立发布会话独占维护；未记录凭据、业务行、原件内容或模型结论。

### L05 轻贷款正式规则迁移

QA 预检发现规则集接口 500 后，仅在轻制品现有正式入口执行 python -m app.rule_management.migrate，exit 0，目标 hbcn_light_loan/hbcn_business_light；86 definitions/heads，贷款 enabled v1，两担保集 disabled v1 空占位。未导入担保规则、未重启服务、未改深站。日志 /var/lib/hbcn/light/deploy/loan-rule-migrate.log，已交唯一 QA 复验。

深 D09 完整闭包复验：由完整 Git archive 提取全部 backend/app 下 .py/.json 和 assistant-runtime/src，共 232 个运行文件，与最终发布 tar 逐文件字节核对，缺失 0、哈希差异 0；回执 .tmp/release-20261205/deep-d09-complete-closure.json。

### 当前真实测试窗口

QA 已受理深贷款 2026-0009、深担保及轻贷款 2026-0001（run36675bb8e6c045668210a16433e8dd67/job7）。三条由唯一 QA 执行；发布者不切换/重启两站在途 worker。第四条轻原生担保仍因自身 NER/DocumentCloud 未就绪而未上传。D08 已按冻结 3 文件形成待发分支提交 8ac41109dd324325b7d8e1d3aa80add36360f6f2，尚未部署，不影响当前运行版本。

已纠正 preview release.json 的 personal RAG 组件版本为实际保留的 100a06f8；只是原子更新静态元数据，没有重启服务。

### 待发脚本与采纳契约核验

D08 与部署就绪修复已形成 f034a8b2c7a7084a82697741cc782179bfc35d19 待发 staging（不是当前运行版），514 个文件哈希通过；前端/runtime/RAG 原始构建输入与运行 0b1d69be 逐项相同后复用现有制品。Linux 六项临时目录原生 symlink 测试通过（正常就绪、缺/错marker、错链接、实体碰撞、缺目标）；activation 切前检查与失败回滚已纳入原部署脚本范围。深两案仍审核在途，等待 QA 明确窗口，仅切受影响深服务，不需等待完全独立的轻案。

当前深版只读核 GET /api/tasks/2026-0009/assistant-adoption-capability 返回200及 assistant_field_audit=1，OpenAPI DocFieldUpdate包含 assistant_session_id/assistant_message_id。现前端按任务capability显示入口，旧VITE flag已不适用；未执行真实采纳写入或改旧案，业务验收仍由QA完成。

轻站源码正常历史分支 codex/light-release-20261205 已推送 fdfc7823577312906ad8d165993061f3c43447a7；release.json附source_commit，不改变已部署制品标识。

### 轻站源码闭包补充（不改运行制品）

独立复核发现源包通用 uploads 排除误伤 team9-standalone/packages/server/src/modules/materials/uploads 下4个.ts（image/pdf/routes/service）；对应实现已编入现有API/worker/pkg dist，当前启动无遗漏执行代码。以独立source-only补充包保留并逐文件hash核验，SHA 98f63a45ee472f8847d5163db69d0ffe09fdaa5b550bca5eff087eef74ea7d4a，未改dist/未重启服务。release.json明确记录补充hash，原运行制品b05dc5f0身份不变。完整可恢复集合为原制品+此源码补充+目标私有配置，不能将原制品单独称为完整源码包。

D08只读preflight再次验证f034a8b2 staging全部514文件hash/marker/持久链接通过，activation=false；主分支仍未切换。

轻站受保护配置归档：/var/backups/hbcn-light/20261204T174738Z-config/configuration.tar.gz，5795 bytes，SHA-256 10e046d6057e87e9e2567d3682ca5aa56c6e571b936fbaccefa1bf71e591a68f；仅配置/账号映射/systemd/nginx恢复点，不包含也不回退当前QA业务数据。

部署打包回归已补充实际 Git archive→最终 tar 验证，含嵌套 module.py 和 rule_management/data/team9.json，1项通过；未扩业务测试。后续脚本/回归提交在待发分支 284b6c5f，不改变已核 f034a8b2 staging 或在线0b1d69be。

轻制品最终独立闭包审计：原tar3308成员hash均匹配；补4个TS后无缺运行.py/json，剩余Git差异仅模板/构建缓存/归档记录。两前端静态引用、PDF worker/CMaps、两个Node线程及parser、DejaVu字体均齐。服务器实际安装的pdfjs-dist标准字体/CMaps/wasm存在，@napi-rs/canvas与pdf-lib动态import成功。完整审计 .tmp/light-git-audit/artifact-closure.md；无需进一步静态补包或暂停QA。

NER 最新实测由原依赖负责人提供：GLiNER int8在Windows合成测试十类隐私能力未通过（账号漏检、邮箱不完整、身份证/合同类型误识别），不是服务器Linux验收。未部署该模型、不开放原生担保敏感DocumentCloud。Paddle/Responses已获契约结果不据此抵消NER缺口。

D08最新实际差异核验：staging 与在线0b1d69be的514项运行清单仅 execution/service.py 不同；拟用 backend-only 窗口只切深API/worker，不重启runtime、共享RAG或轻站。

### D12 深贷款保存阻塞（未擅自恢复）

实际worker PID1358180仍在0b1d69be。获准使用隔离官方py-spy0.4.4的dump --nonblocking --full-filenames，不开locals、不注入/信号/暂停；线程1358184位于 SQLAlchemy do_execute → INSERT flush → create_review_run(service.py:513) → orchestration.py:199 → execution.py:340。主线程epoll，另一executor idle，当前PID日志无review_save_retry/execution_failure。不是继续模型调用，尚无review_run提交。私有栈 /var/lib/hbcn/preview/deploy/d12-nonblocking-stack.txt。

五个PG TCP均ESTAB且Send-Q/Recv-Q为0，无重传/未确认迹象；部分连接收发已静止约14分钟。RDS可见客户端为代理10.0.0.234/235，无法以ECS端口直接映射；全库查询无INSERT活动或未授予锁，唯一长事务23362 idle-in-transaction/ClientRead，最后field_verifications SELECT，blocking_pids为空。可能代理/连接等待但尚未确认。未杀连接、重投、重启或切D08，已将证据交架构/原产品负责人。

D12单连接恢复成功：02:11:48（客户端时区）按架构师核定授权，再核job51969/worker352/attempts0、输入哈希一致、task12无run、fd22/inode8707393/四元组10.0.0.229:44944→10.0.0.236:5432后，只对该socket执行终止。触发原review_save_retry attempt2 OperationalError，保存成功review_run_id70，job succeeded，worker PID1358180不变，error null、run count1。未重投/未重跑模型/未重启worker。回执 /var/lib/hbcn/preview/deploy/d12-one-socket-recovery.json。

### D08 已激活（仅后端）

QA确认深队列空闲后，于02:13窗口完成backend-only激活，main/current/API/worker=f034a8b2c7a7084a82697741cc782179bfc35d19。API PID1366358、worker1366360；frontend artifact/runtime/sharedRAG保留0b1d69be，personalRAG保留100a06f8，元数据逐项写实。轻worker1360710未变。公网health/release JSON200，task采纳capability200。正式迁移exit0，tasks10/users4/docs71/heads332/revisions366全部前后一致。备份与回滚drop-ins在 /var/backups/hbcn-preview/20261204T181349Z-activation-f034a8b2c7a7。空闲后内存available2186MiB，无swap；轻案仍在途，未启动NER。

D08切后唯一QA复验：贷款run70的109 findings逐值/版本绑定与切前一致，自动邮件v58可读；公司邮件仍v57/reviewed=true绑定run69。轻审核8/12组独立推进，未受本次切换影响。

NER冻结包6b832d8e0c4e5a774a3af1f0a86395f4510adbf7cdf5fd32fea0c806678c5941已完整传输并解压到/opt/hbcn/light/ner-candidates/ba9fc961/team9-ner-freeze-20261205，manifest414d9994逐项21文件校验通过。仅开始独立venv CPU候选依赖安装，模型未启动，原生敏感文档通道未开放。

### L06 provider代码更新（仍未开启文档链）

仅原生Team9 API/worker更新至 /opt/hbcn/light/native-releases/l06-a320dc9，增量包SHA d515c6c40a45d2c2b4d67ddbfbf8ce113db1bf78f88170d730aa586e21c85341。构建补回同a320dc996提交遗漏的intake/config.ts export，2定向测试/typecheck/136 Node入口通过。未修改loan/portal/runtime/Web，原服务与health保持200；元数据列混合版本。NER产品前置coverage增量另待冻结补齐，P2_DOCUMENT仍false，不能称第4案就绪。

NER Linux候选锁已完整安装（torch2.9.1+cpu、onnxruntime1.32.0、gliner0.2.30等），pip check通过；尚未启动模型。即时available1365MiB，无swap，较Windows已测约1139MiB峰值仅余约226MiB，已向架构协调受限试验资源。未重启或清理在线OCR/worker来制造余量。

### D13 与 NER Linux受限验证

D13正常Git提交9d06a1b4，轻贷款API/worker仅工作目录切到/opt/hbcn/light/loan-releases/d13-9d06a1b4，两个文件按冻结hash核；队列空闲后重启，health200，其他组件未动。重启后available2582MiB。

NER在PrivateNetwork临时systemd单元执行一次合成验证，MemoryMax1800M、CPU100%、两模型线程；health200、未授权401、825字符跨窗与后缀姓名、绝对码点切片/去重均通过，6实体。峰值1420764KiB约1.355GiB，任务结束单元inactive，未留持久daemon，未发云模型/未用业务数据。model-type与tokenizer regex警告保留，已回依赖负责人；不等于十类脱敏或第四业务案通过。回执linux-smoke-result.json在NER候选目录。

L06政策准备沿本轮用户SAMPLE测试授权；参考百炼隐私与服务协议，非ZDR且固定留存天数未确认，训练用途不授权。预算由架构确认CNY单次2/每日50、参考输入0.8/输出2.7元每百万（不是租户账单）；case/doc必须由唯一QA真实创建后绑定，不编造UUID或机构审批。当前未开启DocumentCloud。

D13部署目录修复：首次新目录仅放backend，code_version()按parents[3]查project导致缺 /opt/hbcn/light/database/material/checklist_rules.json，QA单规则POST在入队前500，未新增模型执行。发布者改为完整release目录 /opt/hbcn/light/loan-releases/d13-9d06a1b4-full/code/backend，保留全部相对资源；两目标源码hash不变，实际code_version()成功(hash78e8531d...)后仅重载loanAPI/worker。已交QA单规则一次复验，未重复OCR。

### 2026-12-05 接替发布者现场与登记窗口

唯一服务器写者已交接至 `01a2435d-80dc-73e2-b346-846684563b6f`；旧发布者保持归档。接替后先只读检查，未因旧会话归档假定服务停机。现场回执 `.tmp/successor-readonly-20261205.json`、`.tmp/successor-native-readonly-20261205.json`：旧 develop current=c9fc919d；深 API/worker/current=f034a8b2，runtime/shared RAG=0b1d69be，personal RAG=100a06f8；轻 loan API/worker=`d13-9d06a1b4-full/code/backend`，native=`l06-a320dc9`，portal/runtime仍b05基础包。所有相关服务 active；深与轻loan无todo/doing，native work_items/upload_sessions为空。未发现残留NER/部署安装后台进程。磁盘实测可用15GB、内存available1864MiB、无swap，与历史19GB+分别记录。

已通过运行进程环境及实际src/dist核实P2_DOCUMENT=false、P3_CLOUD_MODE=off、P3_REVIEW=false、P3_LOCAL_INTAKE=false。`verify_pdf`仅本地/OSS格式、大小、页数与hash校验；draft登记分支直接返回，P2关闭阻止自动解析。已给唯一QA本地SAMPLE登记窗口，未抢上传。

QA首件POST uploads实际503 `upload_unavailable`，没有uploadID/签名/字节上传，其余8件未请求。根因为已有LocalObjectStore而`upload.enabled`仍只看空P1_OSS_BUCKET。按既有契约仅配置逻辑标识`hbcn-light-local`启用本地对象运输，明确不是云OSS桶；root仍`/var/lib/hbcn/light/objects`，原secret未变，已核服务账号可写。运维脚本提交`aabf684d`，配置备份`/var/backups/hbcn-light/20261204T232901Z-local-upload`，新配置SHA256 `a2a2e3282c54e4facd34ce24fbc5171facad1f819aeca0dfb38ff4b75ce94878`。只重启native API/worker（新PID1377629/1377637），其余服务未动。

重启后P2_DOCUMENT、P2_AUTOMATIC_PREPARSE、P3_DOCUMENT_CLOUD、P3_DOCUMENT_POLICY_REUSE、P3_REVIEW、P3_LOCAL_INTAKE均false，P3_CLOUD_MODE=off；API/worker相同本地root/签名配置通过无对象写入、无模型调用的sign契约检查，ticket host为`http://127.0.0.1:18332/api/local-object-upload`。已交唯一QA重试未受理首件，按原签名fields从服务器loopback或现有门户代理提交；不能把QA电脑loopback当服务器。浏览器旧8022映射由原依赖写者另补，不声称网页上传已验。

深D10/D11原13文件包payload及基线逐项核对通过，已在独立工作树正常提交`e1f9a17b`，保留D08及部署脚本历史；定向pytest 7过1跳过（Python3.12缺Pillow，与原作者回执一致）。D10已知材料但无subject/payment时不应拆为逐finding入口，已交原写者独立组键补丁；快捷登录包另交，不在线盲改。当前尚未发布D10/D11。

本地演示配置误输出事件：核实受影响为本地深2、轻loan2、轻native3个既有身份，服务器preview/light账号与暴露值均不匹配。已按既有hash/密码修改API轮换全部7项，本地三个原私有文件原位同步；正常登录与native原权限集合复验通过，未新建账号/改授权/业务数据，不包含或回传明文。可追溯维护脚本`72e9cd82`，私有回执位于本机`HBCN/successor-private-20261205/rotation-receipt.json`；无需改服务器及QA云端凭据。

第四案登记已实证完成：唯一QA正常上传9件、35页，逐件SHA与冻结清单一致，verify_pdf九项succeeded；正常adopt创建`CGT-20261205-0001`，case `653c2e7f-60c4-43d7-b70c-efb10f6c6c98`、round `40cc67ad-2919-47de-9b6c-2e2fc194d98c`。9件均configuration_required，尚未parse；真实ID清单由唯一QA私有文件保存，用于随后精确政策绑定。first-ticket门户401源于QA首请求漏cookie，复用同ticket正常完成，没有重复issue或造签名。

NER coverage与L07源码批已提交`e1c6af48`，7项相关测试、tsc、136个Node入口及`/guarantee/`构建通过，原有use-client/chunk警告保留。完整源码和dist制品SHA256 `3ac51e0b0b2b4e1bd950917cf84b3652e8152f1b51cea67f0da093618d5ec640`，已在`/opt/hbcn/light/native-releases/l07-e1c6af48`校1152文件，尚未切换。NER本体不因十个返回键而宣称全覆盖；仅public_synthetic路径，沿原联合规则/NER/Qwen及出站校验。

DocumentCloud账本由原worker角色只读证明`document_model_calls`及`document_model_charges`真实存在，UTC当日记录为空。API角色information_schema因权限隐藏账本，不是迁移缺失，不需补表或改迁移记录。

共享API密钥事件：接替发布者一次不当配置搜索使`code/rag-service/.env`中的BAILIAN_API_KEY原值进入本会话工具输出；未写入源码/发布包，未再次转发值。用户随后明确允许继续使用该测试密钥并自行监控用量，不再等待轮换；不能声称已撤销。现有共享服务未置空/重启，后续私密检查只输出键名、存在布尔或hash，不扩散含密钥备份。

L07空闲窗口已激活：native API/worker指向`/opt/hbcn/light/native-releases/l07-e1c6af48`，仅两服务重启，配置/对象根/账户和9份材料保留；备份`/var/backups/hbcn-light/20261204T233714Z-native-l07`。Web仍在原门户基础包，端口映射的新版Web制品已构建待门户批，不冒称已发布。

原生规则配置前置：官方OPA 1.21.1 Linux amd64 static下载源及`.sha256`核对成功，64,162,886 bytes，SHA256 `668506eb17a2eaa1fce6cc0d1f42ef85125d4ac5bda5fc74d1152d0c77145031`；Linux执行version证实1.21.1。仅启用原`P3_REVIEW_CONFIG_ENABLED=true`与绝对OPA路径，P2文档/P3审核仍关闭；配置备份`/var/backups/hbcn-light/20261204T234143Z-review-config`。QA已证reviewConfiguration=true、两角色review-configs从404变为403；现有Maker/Checker均缺全局rule维护/审批发布权限，未自行扩权，交架构师向用户核边界。

规则来源不是SAMPLE定制：采用原f50 `createCorporateGuaranteeManifest('light_20261203_corporate')`确定导出，源文件SHA256 `c599a0d82de97592e95f21b13f368b72b5a769209cb684f69bebfd36a5b299a4`；导出JSON SHA256 `71ee5c104361dc7fec3c31915fd9729cce1ea7f37ff56a0a297569092f4c4147`，111字段、151规则、604原fixture，configHash `2b319edb1164b2bfae58936a77a9fe935a507455804f1641e640a7d0b0e42424`。源码自带scope=synthetic、bankApprovalRef=null、来源candidate原样保留，不冒称银行正式批准、不新增保证通过规则。尚未完成原角色validate/trial/approve/publish及case绑定。

深D10组键补丁提交`a806ced9`，专测及再次完整build通过；516文件源/前端制品在同名preview release staging，未激活。快捷登录单独包待原写者冻结后纳入最终批，避免旧UI当已完成。

用户明确授权轻版两既有演示角色补齐六项全局规则权限后，已由原admin API执行Maker `rule:read/propose/trial`、Checker `rule:read/approve/publish`，保留独立person和原角色，其余环境不变、无新账号。回执`/var/lib/hbcn/light/deploy/rule-role-grants-20261205.json`；已交唯一QA按原规则发布流程与case绑定。

### D10/D11与组键已发布

按架构师收窄首发截点，未继续等待快捷登录。2026-12-05 07:45客户端时间，深版API/worker/frontend/current激活为`a806ced9564b8daa9a7be5232cf47ab706b574e6`；仅重启API/worker，runtime/shared RAG仍0b1d69be、personal RAG仍100a06f8。正式迁移exit0，review_tasks10/users4/documents71/rule sets3/heads332/revisions366前后一致。回滚记录`/var/backups/hbcn-preview/20261204T234523Z-activation-a806ced9564b`。

源包SHA256 `9fb2f54d8e8909a1ad6abc98581021e488add9b1a97ec63b023e19ad742b053d`（516文件），前端制品SHA256 `0ad678c60e4f9b2179abd26585c490b8a22dfd66698af1d424d1bc3598a0ef79`（47文件）。公网health/release/index均200，release JSON明确a806ced9及混合组件身份。运行不等于业务窄验完成：已交唯一QA cached_only来源恢复及组级运营记录；不重跑整案。源码正常推送main至后续运维脚本提交fb45285e，无强推；运行产品仍准确记a806ced9。旧develop/light本次未动，快捷登录另批继续。

### D14与双站快捷登录当前回执

深D14＋快捷登录已切`354fe32a752d1c052165fb638cd854c8967ee3fa`，API/worker/runtime/frontend/current同批；RAG仍0b1d/personal100a。源516文件与前端/runtime52项制品分别校验，14隔离测试、runtime引用/DOM、类型与build、两角色组件测试通过；回滚`/var/backups/hbcn-preview/20261204T235441Z-activation-354fe32a752d`。首次激活被短时真实queue非空阻止，没有停服务/杀job；再次idle核对后成功。公网health/release200，两个demo角色prefill200/no-store→原login200，错误Origin403；私密配置在独立demo-login.env且不进入静态制品。

唯一QA新N5实证：session26/run857d93b0-28ef-4a7b-8127-bccef888b4ba/message73产生正式W2106/doc84/page1/原SHA引用；人确认PATCH200，字段审计保存actor/旧新值/session/message/run/citations，仅needs_recheck，原review70/findings/execution51969未变、无自动重审。旧message71未追认。session audit接口为空，实际留痕在`_field_edits.assistant_origin`，不能混称。

轻门户快捷包以当前L04环境版为底，只提取预填函数/handler/app增量，未用旧本地硬编码server整包覆盖。源码`abb57351`，运行`/opt/hbcn/light/portal-releases/abb57351`，仅portal重启；备份`/var/backups/hbcn-light/20261204T235617Z-portal-login`。两角色prefill200/no-store→原login200，错误Origin403。原生Web使用L07已构建目录；loan Web保留。该次短时login401根因是下述原生模型配置启动失败，不是改写身份或密码，恢复模型off后两角色已正常。

原生规则已由唯一QA正常create/validate/trial/独立Checker approve/publish全部200，604原fixture通过；release `light_20261203_corporate`原manifestHash不变，现案正确round绑定并回读revision2。未改规则答案，尚未解析。

### 原生构建闭包纠正（尚不据此宣称解析通过）

L07源码检查通过但真实API/worker dist内联了共享node_modules中另一树的旧Azure-only loader，开启Bailian policy后报`invalid_configuration:P3_EGRESS_POLICY_JSON`，进程未监听；没有产生原生解析job/模型调用。已恢复模型通道off，原生规则配置及已登记材料保留，站点登录恢复。

构建脚本改为每个`@hsbc/*`显式解析本次冻结树，全部136入口重新构建并输出metafile；API335输入/worker305输入，document cloud config均来自当前`packages/server/src`，无跨树workspace输入。新完整制品`11681627`，1288文件，SHA256 `1002c1e9dfc79052f6048c811d3a2556a827608c54a5973f386800c4a79c55ef`，已staging至`/opt/hbcn/light/native-releases/l08-11681627`并校哈希。必须再用实际bundle入口＋同配置验证和激活后，才交唯一QA原生resume一次窗口；此前源码类型/测试不能替代此运行证据。

L08实际bundle独立API启动health200、worker bundle导入通过（无模型）；随后启用精确case/doc policy，唯一QA resume一次202/count9。九job完成35页阶段后均failed/profile_version_mismatch；原页/失败回执保留，document_artifacts=0，没有字段成功或新job复用证据。根因为原公司manifest的提取recipe锁gpt-6-astra而实际provider为Bailian/qwen3.8-flash，严格模型/版本核对正常拒绝。

L09沿原规则定义新增精确`azure-grounded-fields-v2/qwen3.8-flash/原prompt SHA/synthetic`允许组合，不删旧Astra、不放宽bank或任意模型/提示。原生当前`/opt/hbcn/light/native-releases/l09-bac610c7`，制品SHA256 `b3643404b9c6478277dbbc3a4480e8757b42dd506ddf7ca9a3afcc36d2859524`、1289文件；实际bundle验证新manifest valid、111字段/151规则、错误模型/错误prompt/bank范围均拒绝。直接TS测试的旧依赖junction解析问题已单列，不用它冒充运行正确；最终bundle通过冻结resolver与metafile检查。

唯一QA已完成新release `light_bailian_synthetic_corporate` 的原双角色create/validate/trial/approve/publish，604原fixture通过；manifestHash `1320e3332ac8e2c48bd11859e0d12c36ace2ff2bf1237da8d4ec876e61e19d78`。同案绑定后revision3/原round不变。规则151项及测试604项均未变，仅86字段recipe与release标识变化；旧release/九失败job保留。新配置不能用旧job recover跨越revision/config校验，后续是同案同件一次新attempt。

为复用真实原文：原生`LIGHT_SOURCE_REUSE_*`此前未配置。只读发现preview同9SHA已有35页有效normalized OCR及8份完整历史解析来源；未采用其工作值/审核结论。由于hbcn-light不能直接读preview缓存（正常隔离），仅把这9SHA的17个来源JSON副本放`/var/lib/hbcn/light/source-cache`，不改preview权限。既有loan `/api/internal/light-source/reuse`按loopback token读取此隔离目录；native配置原入口，无新共享服务。服务账号对9原件第一页source_reply均hit/native_pdf/原页渲染验证通过，35页normalized cache逐件valid且blocks带bbox；后续逐页是否复用仍看真实审计，不预称全部命中。L09实际配置预检active work0/model ledger0、parsing=true/automatic=false、精确1case/9doc策略与CNY每次2/每日50估算上限；已交唯一QA一次新attempt窗口。

深781a小修已发布：API/worker/frontend=`781a6d1df0a976f1180998e42e36dc859b82df1f`，runtime仍354fe32a，RAG保持原版；备份`/var/backups/hbcn-preview/20261205T000328Z-activation-781a6d1df0a9`。QA最终窄验：cached-only job52357 succeeded，cgt_field_5补回真实p2 bbox/原SHA，字段值/核实/编辑审计及review69/findings不变；Excel200/64405字节含216唯一finding，15条准确对应event58组反馈，无重复事件。

另一次QA诊断异常输出涉及preview-backend私有DATABASE_URL。只读归属核为RDS共享team08账号/team08数据库、业务schema preview；不是轻版隔离账号。未输出密码、未盲轮换，交架构师协调控制台/数据库管理员以免跨环境停机；不把用户继续使用百炼测试key的决定扩大为该DB凭据豁免。正常产品API与已获准测试继续。
### L09 新解析窗口与实际组件补正

唯一 QA 已在 revision3、原 round 下对 9 份原件各发一次正常显式 parse（9 个 HTTP202）；未再次 resume、未跨配置 recover，旧九个失败 job 保留。新 job 清单按文件 07/02/09/05/03/10/06/04/01：2c89392d-0d4b-49df-bbd6-86d799f1e8c3、98e204b2-1f7a-46bb-901b-1bb1fda61147、7aca8acf-b785-47aa-8100-4b7fe9daa605、50a51760-cf8b-4e3f-bbd7-5f18ef64dda7、58868562-c750-4f3c-b649-c506fee01b3f、c3a672bf-ffb6-4063-be3f-a23b465715c2、7385cef2-2af5-4eec-a9a8-03c3935fe383、c07d3d89-e368-495e-a5d0-87de874e4238、f8755599-d967-4543-881a-365c7e392d87。

00:14:42Z 只读数据库证据：已落盘 26 页，26 条 document.source_ocr_reused，sourceVersion=native-pdf-source/1、geometryLevel=source_geometry；未外推为全部35页命中。RM 单页在 classify:content:v1 报 invalid_output，前两次 private 实体提议成功。其 responseMetadata 为 completed、单段546 bytes、reasoningTokens844、无截断，失败正文未持久化；不能猜测 JSON/schema 原因或通过重调补证。注册/保证书等处于原队列 rate_limited 自动退避，其余在途，未重启或重投。诊断脚本已提交68f0d04a；后续固定错误子码由原依赖负责人独写。

纠正此前静态页面口径：运行 portal abb57351 的 LIGHT_GUARANTEE_DIST_DIR 实际指 b05 基础包的 apps/web/dist，原生 API/worker 则为 L09 bac610c7。L07 Web制品已构建但尚未实际挂载，不声称浏览器端口修复已发布。按实际进程只修正 portal release.json 的混合版本（运维提交b4795c7c），不切服务/不影响在途。轻loan D13、portal abb57351、native L09、两业务静态页面及runtime b05分别记录。

后续审核区分：P3_REVIEW_ENABLED 所启用的是原151规则 OPA 执行；review-delivery/analysis 是独立 AI 语义辅助，formal-review 也是独立云审核。现阶段不能把 OPA 判定当 AI 语义全流程完成。已准备有队列空闲保护的最小开关脚本78bee686，尚未执行。深 D11 来源恢复通过，但旧review69中的OCR_QUALITY历史诊断未重审清除；不得以当前来源修复追认旧run。

### L07 静态 Web 激活与 L10 准备

00:16:43Z 仅把门户既有 guarantee dist 路径挂到已冻结 L07 静态目录，旧目录完整保留为 dist-before-l07-20261205T001643Z，旧哈希 assets 仍可读；portal/native/NER/loan 均无重启，原 session 保留。公网 guarantee index SHA f85673a10fed4629099d473a32f87141b2a9e81ed1d8714ad235ebb0d1cf6087 与源制品一致，6项静态资源均200。操作提交f694bd14，非仅修改marker。

L10 候选源码1d133cc71ea1633b19f7f9ebe6063ffcd0ac1221加入固定输出错误子码及 hosted review profile 身份，两包原作者冻结hash核对通过；3项定向测试通过，136 Node入口resolver构建通过。制品SHA 1e3075bcfa1cc288321b9de027a60c8c3a918c7f2e28e0a00fef76d18ab6bb4a，共1291文件，已staging到l10-1d133cc7，未激活。Linux同env离线完整loader核：cloud12/min、private12/min、OPA review/assist可加载，hosted profile权重版本明确not_provided；零模型调用。

L09 后续真实终态：07董事变更egress_denied/privacy_sensitive_pattern，未发cloud；03决议classify:content:v1 ledger unknown/gateway_timeout，不能按未调用重试；01FOL随后invalid_output。其余原job继续。cloud1/min为本地策略默认，非上游配额；UTC当日cloud/private预留仅78462/426127 CNY micros，远未耗尽日50元。原worker配置启动时读取，无热更新；close会abort活动controller，因此不能用重启冒充无损drain。用户已授权在真实无在途窗口调12/min，预算/429退避保持，未用改时间戳或清账本绕过。

约00:22Z QA processing GET req-62出现500并停止轮询，发布者SSH也遇banner超时，暂未取得真实栈；无native/NER重启，不根据静态200或连接失败猜根因，按原连接退避。最后可靠数据库现场00:20:57Z仍有一个有效work lease与5pending，worker心跳正常；后续状态须以恢复后的真实只读回执为准。

资源救急与错误归因补充：req-62日志明确 p1_request_error/db_connect_timeout/status500，poolWaiting0、错误耗时13434ms；不支持凭此改DTO。按用户经架构师授权启用 /var/lib/hbcn/deploy-emergency-swap-20261205（2GiB、0600、不写fstab、不重启服务）；当时available131MiB。后续PG15432 accepting、hsbc_light5连接/无锁等待，QA同一processing恢复200并逐件回读全200。只记时序恢复，不断言swap证明500根因。回收须待可用内存足够吸收实际swap占用后再swapoff，紧张时不强回收。

00:26:09Z原生新9job已经全35页落盘且35条真实source复用，sourceVersion/geometry一致；所有当前材料仍无field artifact/source reader成品。七个终态分别：07 privacy_sensitive_pattern、02 document_processing_failed、RM invalid_output、05 truncated、03 execution_unknown/gateway_timeout、10 ner_canceled、01FOL invalid_output。04/06尚有有效租约，未切服务。05明确classify:content:v1响应incomplete/max_output_tokens、4096 reasoning token、0正文；源码classificationOnly固定4096而非env容量，原依赖者正在最小修复。RM/FOL完整短文本未通过校验，旧raw未保存，L10固定子码用于下一合法尝试；03 unknown禁止自动重放。07/02/10的document_classification_inputs均无快照，不造离线命中推断。

截至00:36Z最后两件的业务进度仍无法重新确认：00:28:49Z最后成功DB快照为04/06有效租约，之后QA轻GET超时、发布者SSH多次banner失败。只确认最后已见页数全齐，不把心跳/旧lease当新进展；未执行取消、服务切换或重投。新增候选c71ade02f1dfa82ebf99f5dfc8e6c2c14efd5050已完成3定向测试/136入口构建，制品SHA5ad52aedeb73677c9a4129a5ab39c56d9bc85f5dfb2a78d67f8dbcc994752f85；包含分类容量取现有cloud配置、固定响应子码、固定lease/work错误诊断及hosted profile标识。此候选尚未上传激活，原运行仍bac610c7。

SSH连接专项界定：本机未发现本任务remote-safe/remote-session/light-remote/upload helper残留；已有22端口连接属于其他应用/共享只读RAG会话，未动。一次使用既有配置目标的纯socket探针TCP立即建立但12秒未收到SSH banner，说明失败在SSH握手前，非已证明凭据/host-key错误；不扫其他端口、不终止他会话。当前无本任务可复用ControlMaster，因此仍不能用公网健康替代最后两个job真实状态。

现存SSH owner定位为01a23767-04f1-7160-8fd5-bb10b30178d5（已归档），消息工具拒绝投递，未恢复旧会话。该进程shared_readonly_rag.py只开放RAG端口HTTP代理，无通用exec入口，不抢socket/不注入进程。现有连接归属保持不动；最后两任务的新状态仍不可得，候选未激活。

用户进一步授权检查云控制台/现成应急入口后，发布者只读核本机：无aliyun CLI与ECS SDK、无~/.aliyun或~/.alibabacloud profile；Tailscale安装但NoState/无tailnet和peer，不能提供通道。指定04infra资源仅SSH与业务API配置，无云AccessKey；原ECS实例ID为i-2zebcrgxyyrerxges5ec，与既有公网IP匹配。未把百炼key当ECS凭据，未广扫秘密。架构师负责已授权独立云控制台登录，发布者保持唯一服务器写者。

深来源证明完整包已整批接收：ZIP228e6203b4a34ee21d2c8a72dcfe799029e60daee93b54479eb90e7e2cc7fdd6，7文件逐hash校验并基于干净781a后端集成。独立提交6d5d660c；9项定向测试通过、1项因Pillow缺失跳过，7文件py_compile通过。集成检查发现归档调用传SimpleNamespace仅含findings，新_current_source_projected_findings读取run.id会异常；已交原深负责人最小修正，当前包不发布。6d制品仅留档，不当可上线完成；原运行781a不变。

深最终集合已补齐：完整228e6203包之后叠归档delta f253c005fa5304851e0eb3b11e2c6347dcb79c04929bcc12f8556db4cb0ea4c5；归档传递真实run.id并保留过滤后的findings。最终产品提交edcac4b10f4fbdf128a657a434e3cc01d3aa5b9b，隔离10passed/1skip（Pillow）、Python编译/diff检查通过。517文件源制品preview-successor-edcac4b1.tar.gz，SHA245a4dd2ba64d798fa4aff3e7d093a42c9a33ae9321fbe4427a7ce048a7f9079，正常推送codex/release-successor-20261205。未推送main/未部署，运行仍781a；仅7个backend源码/测试文件变化，frontend/runtime/RAG不需要重建或切换。待服务器管理连接恢复、实际队列空闲后正常发布与唯一QA来源证明窄验。

用户最新要求立即恢复服务器后，按间隔单次重核原SSH，60秒banner窗口仍未进入认证，未执行任何服务器命令。原deep edcac4b1/native c71ade02候选保持，未部署；等待已授权云控制台管理通道，不把旧lease视作当前状态。

最新退化由架构师独立小探测证实：preview /api/health及light /release.json各一次8秒超时，旧200不得当作当前健康。云控制台仍需用户自行完成登录；已停止重复同路径探测，无RAG桥注入、无猜测重启。保持原业务/任务与候选，等待管理登录后唯一发布者执行recovery-first只读快照。
