# RAG 数据与原件协调备份、恢复

0.5.6新增同schema的document_text_corrections表，保存受控修订前后正文与主体。整schema归档和storage_audit全表清单会包含此表；不能只备份documents/向量而漏掉修订历史。恢复后核对所有表和原件SHA、最新撤回/授权，再开放复核。第18节旧演练早于新增审计表；[报告31节](../RAG模块流程验收报告.md#31-10月23日追加复审修订审计表协调恢复)补齐0.5.6隔离同库同名schema恢复：3份合成原件、4条修订历史逐字段一致，内容篡改可检出，恢复后仍待复核/拒绝/撤回。此轮向量表为空，不新增向量检索验收；目标跨机、权限、保留/销毁及最新授权仍由部署方验收。

本页是模块部署手册，供部署负责人执行；不替代企业备份策略、RPO/RTO、保留与授权签认。采用PostgreSQL官方pg_dump/pg_restore，不复制运行中的数据库文件。程序入口`python -m app.storage_audit`只读核对，不停止服务、不备份/恢复、不批准开放。

```mermaid
flowchart LR
  A[确认目标 / 授权 / 版本<br/>关闭业务入口并停全部RAG写入者] --> B[核对无活动入库<br/>生成数据库与原件绑定清单]
  B --> C[pg_dump custom归档<br/>复制原件卷 / 两份归档SHA]
  C --> D[受控空目标<br/>扩展 / 角色 / 配置准备]
  D --> E[pg_restore单事务<br/>还原原件 / 清单逐项比较]
  E --> F[核对备份后的撤回和授权<br/>当前审批策略 / 范围 / 身份]
  F --> G[隔离启动 / 固定验收<br/>部署负责人签认后开放]
```

## 备份边界

- 明确实例、数据库、schema、向量表、原件卷和代码/配置/模型/质量版本。RAG之外的法规参考/记忆注册表、主体授权文件、Secret、数据库角色与扩展单独列清单；schema导出不会自动包含它们。
- 先阻断业务入口，停止该数据集的全部写入者并确认进程已退出；只停一个Pod不代表其他实例/导入脚本已停。不要停止共享数据库或别人的服务。不能证明写入者已停时，本流程不能称协调快照。
- 原件卷包含待复核、失败、隔离及撤回的留存文件。备份是受控敏感资料，即使普通接口已404也不意味着备份内没有原文；使用经批准加密、权限、存储和保留策略，禁止提交Git。
- pg_dump客户端不能旧于源数据库主版本。先记录客户端/数据库实际版本，确认目标PG/pgvector和库依赖兼容；本轮临时环境为16.15，不能把它写死为所有部署的要求。

## 已停写时的操作示例

以下路径是明确的示例目标，部署方替换为审核过的实际值；Secret放受限libpq service/pass文件或Secret管理器。PGSERVICEFILE/PGPASSFILE不得提交，不把口令/DSN写入命令行、日志或归档。目录提前创建并限制服务账号/备份账号访问；`snapshot`必须是新目录。

```bash
# 环境提供 PGSERVICEFILE、PGSERVICE、PGPASSFILE 和RAG运行配置。
# 此处示例schema必须与RAG_DATABASE_SCHEMA一致。
python -m app.storage_audit --schema hbcn_rag --data-dir /var/lib/hbcn-rag \
  --write-inventory /secure-backups/snapshot/storage-inventory.json

pg_dump --format=custom --no-owner --no-privileges --schema=hbcn_rag \
  --file=/secure-backups/snapshot/rag.dump
tar -C /var/lib/hbcn-rag -cf /secure-backups/snapshot/originals.tar originals
sha256sum /secure-backups/snapshot/rag.dump /secure-backups/snapshot/originals.tar \
  /secure-backups/snapshot/storage-inventory.json
pg_restore --list /secure-backups/snapshot/rag.dump
```

本清单对同一schema内每张带主键的模块表，以主键顺序记录行数/内容摘要，并核对列、约束、索引定义摘要和每份登记原件的SHA/大小。拒绝缺失/篡改/不安全路径及queued/processing；不发Embedding/模型请求，不创建schema或目录。成功才生成新清单，已有文件不覆盖；仅观察绑定一致性，不自动证明其他写入者已停。Windows清单还需设置受限ACL，0600不等于完整Windows权限配置。

清单不含正文/凭证，但有资料UUID、状态与摘要，仍留受控备份范围。归档哈希和清单本身也需受保护的外部记录/签认；不能以可被同时替换的本地SHA文件证明来源可信。保存代码commit、依赖/运行版本、模型/维度、质量策略、schema/表名和外部依赖清单，配置快照不明文包含Secret。

## 恢复到空目标，先保持入口关闭

先校验归档来源、外部登记的SHA和兼容版本。恢复会执行源数据库定义，来源不可信的归档先离线检查。新目标必须没有该schema/已有业务数据；不要用`--clean`覆盖现有业务库，不把`--schema`当改名功能。跨库恢复仍沿用归档内schema名；由部署方明确目标数据库和依赖，不用文本替换SQL改名。

```bash
# libpq环境明确指向空目标数据库；仍用受控配置，禁止照搬生产凭证。
pg_restore --exit-on-error --single-transaction --no-owner --no-privileges \
  --dbname=service=rag_restore /secure-backups/snapshot/rag.dump

# 原件归档只解到已核对的全新受控目标；先检查成员无绝对/上级路径及链接。
tar -tvf /secure-backups/snapshot/originals.tar
tar -C /var/lib/hbcn-rag-restored -xf /secure-backups/snapshot/originals.tar

# 配置RAG指向该恢复数据库和原件卷。先用只读核对，不启动会建表的应用。
python -m app.storage_audit --schema hbcn_rag --data-dir /var/lib/hbcn-rag-restored \
  --expected-inventory /secure-backups/snapshot/storage-inventory.json
```

`rag_restore`是部署方事先准备的libpq service条目，不是模块自带可用地址。pg_restore使用新目标角色，`--no-owner --no-privileges`意味着原角色/ACL须独立配置、验收；pgvector等扩展、外部参考库也须明确准备。原件目标所有权/权限按实际服务账号设置，不能因复制为root文件导致应用不可读。

## 开放前必须核对

1. 清单完整一致，原件逐字节一致，全部表行数/摘要和索引/约束一致；缺文件或清单不匹配则保持关闭，不通过重入库/重新Embedding掩盖恢复缺失。
2. 核对备份之后的最新权威撤回、质量审批、主体撤销/有效期及任务范围变更；用既有受控接口协调到当前状态，再形成受审清单。旧快照本身不知道未来撤回，不能据此直接重新公开旧资料。权威记录不可得时不开入口。
3. 隔离启动单worker，检查ready/鉴权、ready资料的hybrid与原文窗口；待复核仍0片段/不可检索，撤回仍原件与正文404且查询排除。主站真实JWT/任务ACL和浏览器另验。
4. 固定当前数据版本、恢复目标、检查报告、耗时和部署负责人签认后才开放。原数据库/原件和验证目标不要同时成为活动写入者。

本流程仅验证停写协调备份，不提供在线备份编排、跨实例租约、在途任务崩溃恢复、增量/PITR或Secret恢复。正式加密、保留、跨机/对象存储、容量和RPO/RTO按企业成熟方案另验收。实际试验范围及失败记录由总流程验收报告维护，不能以文档存在代替已执行。

来源：[PostgreSQL pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html)、[pg_restore](https://www.postgresql.org/docs/current/app-pgrestore.html)、[文件级备份约束](https://www.postgresql.org/docs/current/backup-file.html)。


已执行的范围：Linux隔离合成资料冷备恢复30项通过，包括三种状态、全表/原件清单与异常拒绝；恢复在同一数据库同名空schema进行，不是跨机/PITR或正式业务迁移。步骤、耗时与清理证据见[流程报告18节](../RAG模块流程验收报告.md#18-10月23日追加复审数据库与原件协调恢复)和[机器摘要](../docs/acceptance/2026-10-23-coordinated-recovery.json)。备份后撤回/身份协调仍为开放前操作门槛，未实现自动同步。
