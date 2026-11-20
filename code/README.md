# 代码模块导航

评审入口请从仓库根目录 [README](../README.md) 开始。首次运行看唯一的[复现与启动指南](启动方法.md)。

| 模块 | 目录 | 说明 |
|---|---|---|
| 前端工作台 | `frontend/` | React/TypeScript；npm锁文件是复现主路径 |
| 业务后端 | `backend/` | FastAPI业务API、PostgreSQL数据、规则、解析编排及持久worker |
| 助手SDK | `assistant-sdk/` | Python助手接线库；由backend requirements本地引用 |
| 助手Runtime | `assistant-runtime/` | 独立Bun/OpenCode会话运行服务 |
| 知识库服务 | `rag-service/` | 独立RAG API与PostgreSQL/pgvector，使用独立venv |
| 备用OCR | `ocr_service/` | PaddleOCR HTTP服务；按配置选用 |

模块是否启动、外部服务是否可用、业务结果是否正确应分别验证。
