# I09：一次 assessment 执行准备与零付费本地验证

2026-11-04。已交付一个执行脚本与一个输入 manifest，均在私有目录：

`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/i09-assessment-once-01a1966c-v1/`

- `run_assessment_once.py`：25,610 字节，SHA256 `6331b9961dc67107b169f6e3ab65206d3b310be529c1b84fb26150d6a68f7b77`。
- `input-manifest.json`：7,223 字节，SHA256 `e3b612fd4d1b65a423e2f12b7ba104a52be71cc3a1ce3436bdd666f4a10acc55`。

manifest 绑定 27 个文件摘要，包括必要 Python/TS 源码、固定四阶段 Schema、锁文件/已安装 SDK 包清单、实际 Bun/Python 可执行文件、只读 AI 配置来源 `code/assistant-runtime/.env` 和历史原件。模型固定为 `deepseek-v4.1-flash`，输出固定为已有 `tools`。配置值仅真实模式读取，不写入清单、命令行或输出；没有复制 node_modules。

原件仍为 `e1433f17-d1e2-4089-bfc1-9ffe9c050e8f/original`，SHA256 `69787e4511feeaad3ae5c3ca879f85f02369e8a777da58ff946068c0457ed8bb`。从原件读取 Sheet1 的表头和完整 A19:G19，包含 G19 的全部两段条件，形成 295 字符证据；未改原件、未注入预期答案。它是历史归档版本，不是当前召回结果或已确认现行规则。

## 本地结果

最终版本使用已存在的 `C:/Users/28462/AppData/Local/Programs/Bun/bun.exe`，带 `--no-install --no-env-file` 构建到私有运行目录，以实际源码入口和现存依赖启动。只完成构建、健康与一次 stub 契约调用，不运行其他测试或调用实际 provider。

最终证据目录：`stub-20261104-054538-dc1a07/`，`result-manifest.json` SHA256 `0799ca519b32e14f43e31e2968c02950bc9664f67e0f4b9c0b48a17b55df7b30`。耗时 10.188 秒，构建/worker/runtime 退出码均 0；health/ready 均 200；model=deepseek-v4.1-flash、output_mode=tools、阶段摘要核对一致。

`SDKRuntime.complete` 一次，经 `/rag/runs` 和真实 MachineRunner 到本地 stub，返回 `rag_result` 并由原有 `_parse` 校验。provider_attempts=1、remote_attempts=0；诊断 modelRequests=1、toolAttempts=1、rawInputs=1、retryAttempted=false、controlledStop=true。SDK 的 failed 终态来自阻止第二次模型请求，符合现有适配器的受控停止契约。stub 明确返回“本地stub：未执行业务判断”，不计模型或业务准确率通过。

Windows kill-on-close Job 仅拥有本脚本 worker 和后代；总时限 180 秒，连接上限 5 秒、机器阶段上限 90 秒，并为清理预留时间。结束后 owned Job 已关闭、私有临时目录已清除，runtime 60997 / stub 60995 均已释放。未使用 8097、公共配置、公共部署或 PG。

实际 stdout、runtime 请求/SSE、provider 请求/SSE、本地健康、解析结果与逐文件摘要已保存在最终证据目录。首次 stub 成功后补充构建禁自动安装/禁 dotenv 和完整 ready 身份检查，才进行了第二次本地复验；两次均为 0 远端模型调用。没有真实尝试标记。

## 唯一 QA 核后可执行

默认不带参数是 stub。真实模式仅由根会话指定的唯一 QA 串行执行下列一次，当前未执行：

```powershell
& 'E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/rag-service/.venv/Scripts/python.exe' -B 'C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/i09-assessment-once-01a1966c-v1/run_assessment_once.py' --mode real
```

真实模式先原子创建 `real-attempt.lock`，拒绝同一准备重复运行；仅本地代理持有真实密钥并向绑定配置端点转发一次 provider 请求，禁止重定向、传输重试、模型回退及第二次转发。Bun 子进程只获得本地代理凭证，并限制 fetch 目标为该本地代理。消费者继续使用现有 `SDKRuntime.complete(stage="assessment")`、INSTRUCTIONS、runtime_payload、固定 Schema 和 `_parse`，不经过可能追加联合检查的 assess_context。

原始返回和 SSE 私有保存，若返回 usage 则原样记录；未提供时记录未知，不虚构费用。真实成功状态也仅标记 `real_contract_valid_business_not_graded`，业务含义由 QA 对照原文核对。本步骤不证明公共检索、完整四阶段、现行效力或网站来源链通过。

本轮未改变已验收留源修复、公共配置或云服务，未真实调用模型/Embedding/SQL，未重新检索、安装、提交、推送或部署。
