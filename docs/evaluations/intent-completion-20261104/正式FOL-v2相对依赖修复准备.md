# 正式FOL v2相对依赖修复准备（2026-11-04）

状态：按根授权完成独立v2准备，未新启动runtime、未调用SDK、未写PG；已交最小新包供根核脚本/hash。v1为布局启动失败、实际SDK/模型0，不记作模型能力失败；v2实际SDK仍限原预算一次。

v1遗漏的真实相对依赖是`../../rag-service/app/contracts/pkulaw-law-search.json`。该文件本来就在固定320中，v2只在独立staging保留原`code/assistant-runtime`与`code/rag-service`相对布局：复制固定320原37件runtime加1件原契约JSON，每件按原320 SHA核对，不改生产代码/旧source/原19。依赖node_modules只建junction，仍绑定v1已冻34189件清单，没有复制安装目录，不接ROOT v6。

从实际index.ts递归做Bun.Transpiler.scanImports/Bun.resolveSync，完整生产静态相对闭包12件（含index的11TS+1JSON）均解析到固定320字节；SDK/plugin入口只解析不导入。实际导入10个纯业务模块，包括此前缺件的pkulaw-evidence；index会启动服务，故不执行index。沿已审preload阻断网络/serve/spawn，1 pass、52 expect、I/O尝试0。该检查不冒充index真实启动或SDK成功。原prompt逐值一致、45752字符、79来源。

新包只复用已审的五个执行/进程脚本（逐字节相同），frozen.py绑定v2独占OUT、原相对stage及额外契约保护；原v1 27包、37布局及全部失败回执均后核保持。v2使用新nonce，同一正式item `FACILITY_LETTER-01:facility_terms`、task2/doc3、原19及79来源不变；prepared wire相对v1仅nonce改变，未引入旧44/独立预期。

300秒操作期限、原120000ms/32000输出/context1000000/concurrency1、DeepSeek、生产检索权限、一次外层操作/不重试、异常同创建身份清理及OS退出码/8097释放回执均沿已审逻辑。公共18321未探测、可用性未知，个人18322旧503不能推导公共不可用。唯一正式响应出口仍为原formal包此前不存在的real-once/adapter-result.private.json；原19/common/consume_saved不变。I09已完成唯一操作，本v2不再调用I09。

新证据目录：`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/qa-01a1a0f4/formal-fol-sdk-execution-prep-20261104-v2/`；独立stage：`C:/Users/28462/.codex/private/formal-fol-sdk-20261104-v2/code/assistant-runtime`。具体未来一次命令在execution-plan.private.json。

| 文件 | SHA256 |
| --- | --- |
| execution-package.private.json（18件） | `2c807e2f44c10000b9732a3df602f291688f9fa5383d4634af17f2a356e82a9a` |
| frozen.py | `babe9038423894335b8f0bc9377223765b50843c211a81eb014ff0ddd705211b` |
| 原320法宝契约JSON | `ec230ca3db480e6a5e32dd75a31de35d46b8c002562d5dd270447db6fc1c7063` |
| relative-closure-review.private.json | `31927daa74f68a6df2fecb4deda6e07d566a8caa4dde67441b747a6ae2e69e18` |
| prepared-adapter-wire.private.json | `c6214fad168d86fb66605cc92b2b41acb240bad7536a048b87ad505b4e0181a2` |

I09补充核账：原SSE共17事件，递归核全部usage/token键只有一条input3930/output148/reasoning65/cache0，没有额外usage。runtime在提交工具完成时会立刻assistant_result/break/interrupt，终末step-finish可能未捕获；可见step小计不能当全SDK模型请求次数或完整账单。追加`usage-range-addendum.private.json` SHA `345af9d5518d6cbb6a827420dedef7c2b638d5e1937ca998a6e7d46b6c5b5e66`，原actual manifest及响应保持不改，未为核账再次调用模型。
