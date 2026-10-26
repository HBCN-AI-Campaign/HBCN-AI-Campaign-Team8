# 内部 runtime 协议 2 最小验收（2026-10-24）

本记录只覆盖 `lfc-assistant` 的内部 runtime，不代表主站、RAG 或业务审核页面已经联调通过。

> 2026-10-26：保留以下历史真实验收事实。协议2的 `assistant_result.answer` 不是字段/逐规则结构化DTO，也不证明C1已接共享SDK并落表。目标与待改接缝见 [全链路共识](../integration/全链路AI自主初判共识-20261026.md)和 [AI模块架构 §0](AI模块架构.md#0-ai-执行内核与业务落表)。单次空答不能当通过，局部失败也不能直接中止其他独立初判。

## 运行实例

- 工作树：`C:/Users/28462/.codex/worktrees/team8-lfc-modules/assistant`
- 分支：`lfc-assistant`
- 运行时：Bun `1.4.3`，`@opencode/sdk@2.0.32`
- 地址：`http://127.0.0.1:8094`（本机回环，独立于默认端口 8090）
- 当前验收实例：由 `scripts/runtime-protocol2-live-acceptance.mjs --keep` 启动，PID 以当次进程为准；本次记录启动后曾以 PID `30248` 监听 8094。停止时只结束该 PID，不触碰其他模块服务。
- 配置来源：仓库外部的 `E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/assistant-runtime/.env`，仅在启动进程环境中读取；没有复制、提交或打印其中的 key/token。进程覆盖 `AI_MODEL=deepseek-v4.1-flash`，符合 Team08 已确认的日常模型口径。

## 消费者契约

### `GET /readyz`

必须带 `Authorization: Bearer <ASSISTANT_RUNTIME_TOKEN>`。成功响应为 HTTP 200，且至少包含：

```json
{
  "status": "ready",
  "configured": true,
  "model": "deepseek-v4.1-flash",
  "runtime": "@opencode/sdk@2.0.32",
  "assistant_protocol": 2
}
```

缺少 token 或 token 不匹配返回 HTTP 401；就绪检查不创建模型会话、不产生模型调用费用。

### `POST /runs`

同一服务 token保护，JSON 请求至少包含 `assistant_protocol: 2`、非空 `message`、`instructions`、`conversation` 数组和 `evidence` 数组。响应为 `text/event-stream`，事件可包含 `step`、`tool`、`warning`，结束事件为：

```text
event: assistant_result
data: {"event":"assistant_result","answer":"..."}
```

`answer` 为空时必须由消费者按未完成/需人工处理解释，不能当作通过结论。

## 本次脱敏证据

使用一次最小中文请求，未附业务材料和证据：

| 检查 | 结果 |
|---|---|
| 带 token `GET /readyz` | HTTP 200；`status=ready`、`configured=true`、协议 2、模型为 DeepSeek |
| 无 token `GET /readyz` | HTTP 401 |
| 带 token `POST /runs` | HTTP 200；`Content-Type: text/event-stream` |
| SSE 终止事件 | `assistant_result.answer` 非空，返回“运行时已连接”类确认文本 |
| 运行后资源 | 测试脚本可回收子进程；本次 `--keep` 实例仅绑定 `127.0.0.1:8094` |

## 验证命令

在 runtime 目录执行（第二个参数是 Bun 1.4.3 的绝对路径）：

```powershell
& node scripts/runtime-protocol2-live-acceptance.mjs `
  'E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/assistant-runtime/.env' `
  'C:/Users/28462/AppData/Local/Programs/Bun/bun.exe' 8094 --keep
```

本轮还通过了 `bun test`（3 tests / 52 assertions）、`bun run typecheck` 和 `bun run build`。该验收使用获准 Team08 配置和一次最小真实模型请求；没有执行业务材料审核、RAG 检索、主站切换或云端发布。
