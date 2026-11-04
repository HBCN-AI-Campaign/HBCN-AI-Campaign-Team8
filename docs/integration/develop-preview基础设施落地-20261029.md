# develop / preview 基础设施落地记录

> **后续已发布应用（2026-10-29 02:24）**：本文件保留01:36的历史基础设施状态。当前develop已发布dev固定提交d73acf3的完整服务，并验证登录、检索、原件和最小模型调用；preview尚未发布。当前版本、目录、数据迁移和后续更新请读[首版部署与更新说明](develop首版部署与后续更新-20261029.md)，不能再据下表认为develop仍未初始化。

用户本次授权：替换旧部署入口，先布置基础设施；`dev` 对应develop网站、`main`对应preview网站，未来dev合入main后使用相同设施与发布步骤。执行时间：北京时间2026-10-29 01:36:25，01:37–01:38完成云端及本机公网检查。

## 实际结果

| 项目 | 实查 |
| --- | --- |
| develop临时入口 | http://develop.101.201.232.81.sslip.io |
| preview临时入口 | http://preview.101.201.232.81.sslip.io |
| 入口与代理 | 两个域名均解析到101.201.232.81；同一Nginx的80端口按Host分流 |
| 基础设施健康 | 两站 `/__infra/health` 均200，环境和分支映射正确；application=not_checked |
| 当前业务可用性 | 尚未发布应用；首页及API均503，带明确未发布说明，不是可试用业务网站 |
| 旧入口 | IP首页现为环境导航；`/trial/`、`/dev/`、旧根API返回410 |
| 旧服务 | trial和旧助手preview共6个服务inactive/disabled；9001旧dev代理退出 |
| Nginx管理 | nginx.service active/running/enabled，MainPID204026；配置校验通过 |
| 新服务 | 三份共用systemd实例模板与target已安装，两环境应用服务均未启动；模板校验通过 |
| 数据隔离 | hbcn-develop/hbcn-preview独立用户、0700私有目录；双向跨环境目录遍历均被拒绝 |
| 凭证隔离 | 六份环境配置均root:root0600；同环境服务令牌匹配、两环境JWT/runtime/RAG令牌不同，仅检查布尔结果 |
| 原数据 | trial.db仍11100160字节，uploads、旧发布目录和原网站源码均保留，没有读取业务行或原件内容 |
| OCR | 原服务继续运行，健康200；无识别任务 |
| 尚未执行 | 应用依赖安装、业务库初始化/迁移、RDS schema创建、RAG向量/原件迁移、provider凭证配置、业务代码发布、真实业务验收、HTTPS证书 |

同模板、目录、端口和后续发布要求见[设施说明](../../deploy/dual-env/README.md)。安装与回滚源码见 `deploy/dual-env/bootstrap.py`、`rollback.py`；本地当前仍为lfc@d73acf3，没有提交或推送，没有改main。查询到远端dev@d73acf3、main@9e8b041只作为选版参考，不当作已发布版本。

备份及回滚元数据在云端 `/var/backups/hbcn-dual-env/20261028T173625Z/`；源码和说明同时安装于 `/usr/local/lib/hbcn-infra/`。回滚计划只读检查已通过，未执行回滚。备份限代理配置/服务状态，不是数据库/原件的独立备份。

## 本机脱敏证据路径

```text
C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/cloud-infra-preflight-20261029.json
C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/dual-env-plan-20261029.json
C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/dual-env-apply-20261029.json
C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/dual-env-verification-20261029.json
C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/dual-env-public-verification-20261029.json
C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/dual-env-finalization-20261029.json
C:/Users/28462/.codex/visualizations/2026/10/26/01a175d7-3980-73e0-876b-50a7b406d479/dual-env-rollback-plan-20261029.json
```

上述记录未包含模型/SSH/数据库秘密或原件内容。公网验证包含按域名实际访问与直接IP携带Host两条路径，不把仅回环200当作公网可达，也没有把HTTP200当作真实业务流程通过。
