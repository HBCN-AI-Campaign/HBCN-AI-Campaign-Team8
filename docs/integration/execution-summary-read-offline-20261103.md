# 处理记录列表摘要读取：离线修复回执（2026-11-03）

## 已修路径

`GET /api/parsing/runs` 原先读取所有阶段的完整 `ExecutionRequest`（包括大型 `result`），再逐行 `get_execution` 查询队列、建单和最新审核；最后才丢弃大部分字段。现已在 `parsing/task_submission.py` 请求 `stage='parse'`；`execution/service.py` 用显式列投影读取摘要，批量取建单映射、最新 submit/review/refresh 和原生 Procrastinate 作业状态。列表不读取或返回 `result`；详情 `get_execution` 继续返回完整结果与原有状态语义。队列缺作业会报错，不伪装成排队或空列表。未加缓存、状态机或新数据表。

## 禁网验收

- 隔离 SQLite + 原生内存队列的定向回归 9/9 通过。新用例证明：4 个解析请求的列表只做 2 次 `execution_requests` 摘要 SELECT（主行与 submit 子行），SQL 不选 `result`，也不逐行调用 `_job`；经办人只见本人，审核人可见全量。
- 合成建单、submit 失败、后续 review 排队、refresh 失败及工作进程失活的每一步，列表中的最新执行状态、错误码和说明与单条详情一致；详情仍能读出 100 万字符的合成 `result`。PostgreSQL 批量作业 SQL 仅做离线编译与缺作业错误检查，**未连真实 PG**。
- `git diff --check` 对本次修改的已有代码文件通过。完整 `test_parsing_queue_recovery` 额外跑出两项既有路径测试失败：一项旧权限入口期望 503 实得 403；一项运行中解析的旧重试期望与当前行为不符。它们不在本次列表读取路径，未以修改断言掩盖；列表相关两项单测已独立通过。

本轮未启动网站、后端、队列或外部模型，不能把代码回归当作处理记录页面已恢复。QA 在其目标环境加载本版后，需核对经办人/审核人列表、失败与恢复中的最新状态、单条详情及服务器侧时长，并记录原始异常是否消失。
