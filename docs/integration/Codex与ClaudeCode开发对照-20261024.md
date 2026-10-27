# Codex 与 Claude Code 开发对照（2026-10-24）

## 结论

两者不是同一起点的严格 A/B。Claude Code 的分支 `cloud/business-review` 从 Codex 已交付的 `b16e07f`（10-24 17:48）拉出，只在其上加 1 个提交；Codex 的 `lfc-business-review` 在同一基线上又做了 8 个提交。因此下面只比较可核实的事实，不做“谁一定更快”的定论。

## 分支与产出

| 项 | Codex（gpt-6.1-sol） | Claude Code（deepseek-v4.1-flash） |
| --- | --- | --- |
| 分支 | `lfc-business-review` | `cloud/business-review` |
| 相对基线 `b16e07f` 的提交 | 8 个（19:01–19:02 批量落） | 1 个（19:45） |
| 改动规模 | 17 文件，+229 / −55 | 6 文件，+102 / −14 |
| 提交主题 | 字段状态、解析诊断、OCR 失败响应、金额空值、验收脚本 | 初审报告阻断与未决项误显示为可放行 |
| 解析侧同日提交 | `lfc-parser` `21f3dfb`、`c0662e7`（TextIn 主路由 + DeepSeek 真实图像复核） | 无独立解析提交 |

## 当日会话工作量（本地日志统计）

| 指标 | Codex | Claude Code |
| --- | --- | --- |
| 会话数 | 7 个 rollout | 14 个 deepseek-v4.1-flash 会话 |
| 累计墙钟 | 约 15.4 小时（含架构师会话等待/心跳） | 约 11.6 小时 |
| 文件编辑调用 | `apply_patch` 约 141 次 | `Write` 约 101 + `Edit` 约 147 次 |
| 命令调用 | `exec_command` 约 657 次 | `Bash` 为主 |
| 每活跃小时编辑次数 | 约 9（含大量等待） | 约 21 |

## 关键差异

- Codex 的“慢”主要来自编排与等待：架构师会话单条即跑 735 分钟，多数时间是 `wait`/`sleep` 的观察节奏；当日还有百炼中转站代理对 `gpt-6.1-sol` 反复返回 HTTP 400，多次会话被中断。这两项都与模型本身速度无关。
- Claude Code 侧会话更短、更聚焦，编辑密度更高，产出偏向单点修复；其唯一提交是真实缺陷修复并带测试。
- Codex 侧产出面更宽，包含跨模块集成、真实 OCR/多模态证据和页面链路，单点修复之外还承担了架构与验收职责。

## 建议

1. 单分支、聚焦改造业务审核 agent：优先 Claude Code + `deepseek-v4.1-flash`，编辑密度高、上下文集中。
2. 跨模块集成、架构决策与验收编排：继续用 Codex，多会话并行和文档/证据管理是它的强项。
3. 在 Codex 里改用 `deepseek-v4.1-flash` 后，单次编辑速度应接近 Claude Code；“感觉没变快”的主因是之前 `gpt-6.1-sol` 走百炼代理报错以及编排等待。
4. 两边的业务审核分支需要合并时，先确认 `cloud/business-review` 的修复是否已被 `lfc-business-review` 的后续提交覆盖，避免重复。
