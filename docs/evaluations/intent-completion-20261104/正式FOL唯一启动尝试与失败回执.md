# 正式FOL唯一启动尝试与失败回执（2026-11-04）

根会话已审最终包并明确授权后，唯一执行固定venv `run_once.py --execute`。结果是**私有runtime启动失败，尚未进入adapter/SDK，不存在正式业务响应**。没有补跑，没有PG、OCR、视觉、C1调用，没有挪用旧FOL-01结果。

失败操作与环境：从独占 formal-fol-sdk-execution-prep-20261104-v1 运行持柄wrapper，使用固定320/v3复制出的37件runtime、已核node_modules junction。runtime.stderr 原错误：`Cannot find module '../../rag-service/app/contracts/pkulaw-law-search.json'`，调用方为私有runtime/src/pkulaw-evidence.ts。该契约文件在固定320原目录中，实际hash与320清单一致；问题是短目录staging没有对应相对兄弟路径。纯parseRun capture没有导入完整index，因此不能代替真实启动核验。本次没有把该本机布局错误归因于模型、法宝权限或公共RAG服务。

实际runtime OS退出1，launcher OS退出1，executor未启动，外层shell退出1；总42.781秒，未达300秒上限。SDK操作0、模型调用0、readyz0，无provider账单用量事件；该次可归属token及费用为0（依据未进入SDK/provider，不是依据SDK上报cost=0）。原formal包real-once仍不存在，因此不制造adapter/SSE/HTTP回执。业务标题/子项评分暂无材料。

创建身份清理回执remaining_owned为空；最终8097监听数0、端口检查OS0。固定320、原19、37runtime、最终执行包及依赖清单绑定重新核对保持。未修改产品源码、旧包、旧响应、共享索引或用户站点。

独占证据目录：`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/qa-01a1a0f4/formal-fol-sdk-execution-prep-20261104-v1/`。

| 原始回执/复核 | SHA256 |
| --- | --- |
| formal-actual-failure-review.private.json | `bb7fa37187a52ad3ccf458e7bebcba90cb1f82de3e014a95b2383838c1f4ea11` |
| runtime.stderr.log | `031396d2a15e7b6c95269d319253923e8c8621637aebad531de7261a35cf2cec` |
| outer-exit.private.json | `6561ad8d8ce8aeac85ec16d7b16e679752bec04f597a045e4f4d22a199e405a1` |
| runtime-cleanup.private.json | `1e5cdcf6169db8c9baf539a4ac50e66922d4c04e67df1720f9528d918d1ed2a5` |
| outer-port-recheck.private.json | `c9d0b47c71e5b6829092bb1e5b7b7d96b29a4c35098ccaff36bb04dbabdfbb13` |

按根会话明确允许的独立后续，只有在本次已结束、创建身份清理完成和8097释放后，才串行开始已审I09 v3的唯一尝试。该独立项状态另记，不视作FOL通过；本次FOL失败不自行修复再跑。
