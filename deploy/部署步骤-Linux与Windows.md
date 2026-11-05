# 部署参考（Linux / Windows，历史内容选择性保留）

> 本文由dev历史手册选择性整理。当前[001验收与集成范围](../docs/integration/001-当前规划意图与验收-20261105-200719.md)、实际配置及负责人的发布窗口优先；本次仅保存源码和本地合并，没有执行部署、迁库或服务重启。
>
> 完整历史命令保留在[dev原提交的手册](https://github.com/HBCN-AI-Campaign/HBCN-AI-Campaign-Team8/blob/8d62c5ca7df32ebb30acbd34d007d897425b7cb4/deploy/部署步骤-Linux与Windows.md)，其固定端口、超时、模型、OCR、种子账号及隔离模式均属于当时示例，不能直接作为当前站操作步骤。

## 组件与顺序

平台涉及frontend、backend API、队列worker、assistant-runtime，以及实际使用的OCR/RAG服务。先确认目标环境已运行哪些组件，复用既有数据库、原件目录和解析缓存；再准备依赖服务、runtime、API、所需worker及前端反代。停止或切换服务应由该环境负责人安排。

| 项目 | Linux | Windows |
|---|---|---|
| Python解释器 | 对应组件`.venv/bin/python` | 对应组件`.venv/Scripts/python.exe` |
| 进程托管 | 沿已配置的systemd服务 | 沿已配置服务或专用终端 |
| 配置注入 | 沿现有EnvironmentFile或受控环境 | 沿组件受控环境及本地.env |
| 日志 | 对应服务journal或既有日志目录 | 对应服务日志或启动终端 |
| 前端 | 同版静态产物与既有反代 | 同版静态产物与既有反代；开发站使用Vite |

## 发布前核对

1. 记录源码SHA、实际运行路径、现有配置来源及回退版本。先盘点端口和进程归属，不覆盖其他人在运行的目录。
2. 使用目标环境当前的数据库、schema及执行模式；配置定义以`code/backend/app/config.py`为准。SQLite隔离测试不等同真实网站环境，不据示例切库。
3. 数据库结构升级沿`code/backend/app/execution/migrate.py`及既有迁移历史处理；本版不执行远端写死schema的SQL，不重置或重seed已有账号。
4. 模型、OCR及RAG地址取已核实的当前配置，凭证留在受控环境。TextIn主解析与备用OCR沿当前授权和代码，不把历史Paddle示例当路由优先级。
5. runtime与backend的调用令牌、RAG调用令牌分别与对应服务匹配，不把不同用途令牌误写为一份。具体变量见各组件配置定义与模板。
6. PostgreSQL队列模式需对应worker消费。API返回202只表示已接受，不能代替执行完成证据。
7. 前端构建入口见`code/frontend/package.json`：根路径`npm run build`，trial子路径`npm run build:trial`。Vite的`HBCN_API_TARGET`只用于开发代理；生产请求由实际反代配置接到API。
8. 上传原件、解析缓存、RAG原件及数据库与代码版本目录分开保存；换版保留这些真实资料，不因换路径重复OCR。

## 切换后的确认与回退

用该环境正常账号核对登录、上传/解析、审核落库、页面、原件引用和导出，区分服务存活、静态检查及真实业务流程。缺坐标说明不能定位，不伪造定位或自动改审核结论；慢任务继续显示真实处理中。

回退保留旧源码、配套前端、配置及必要数据版本，沿目标环境已有切换方式实施；不以删库或覆盖原件作为回退手段。历史手册中的systemd/NSSM命名、固定端口批量停进程、默认密码及一键脚本不作为本版执行建议。

部署属于另行授权动作；本文保留操作顺序和平台差异作为参考，不宣称目标环境已按本文验收。
