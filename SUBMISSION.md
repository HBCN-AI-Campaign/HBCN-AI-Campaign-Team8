# 源码版本与运行边界

- 分支：`summit`
- 源码基线：Preview提交 `0bef5bee3f0a7bd8c97c2651e47df0b8efaaf159`
- 静态核对、定向测试或历史回执不等于首次安装后的全链路业务验收。
- Preview前端使用本基线；Preview后台服务可能仍运行先前发布版本，不应声称六个线上组件都运行同一SHA。

## 六个模块

| 路径 | 职责 | 运行边界 |
|---|---|---|
| `code/frontend` | React审核工作台 | Node/npm；代理业务API |
| `code/backend` | FastAPI、业务数据、鉴权、解析编排和持久队列 | Python独立环境、PostgreSQL业务schema、独立worker |
| `code/assistant-sdk` | Python侧助手调用适配 | backend requirements中的本地路径依赖 |
| `code/assistant-runtime` | Bun/OpenCode执行、模型和工具调用 | 独立服务端进程和匹配令牌 |
| `code/rag-service` | 知识解析、向量/词法检索与原文 | 独立Python环境和PostgreSQL/pgvector；machine-runtime可选 |
| `code/ocr_service` | PaddleOCR备用服务 | 按配置选用的独立服务 |

## 包含和排除

保留应用代码、迁移、依赖锁、测试及运行所需规则和JSON契约。排除真实业务PDF/扫描件、业务Excel、私有运行截图与回执、`.env`、密钥、业务数据库/知识库索引、缓存、日志、虚拟环境、构建产物、依赖目录和本机临时文件。测试fixture和文档内运行JSON按路径单独列入清单；保留测试路径不代表真实材料可随源码分发。

ZIP旁的 `MANIFEST.sha256`、`EXCLUSIONS.txt` 是本次包的文件与排除清单，不是全仓二进制脱敏证明。

## 外部服务与资料

真实解析/审核可能依赖经批准的TextIn或Paddle OCR、百炼兼容模型API、Embedding API、PostgreSQL/pgvector及助手runtime。服务地址、密钥、数据用途授权和额度须由交付环境单独提供；示例占位符不可直接用于运行。公共规则/名单/日历等资料不随源码代替部署数据，需由获授权维护者导入并确认检索可用，再在规则依赖中配置资料编号与版本。私有索引不随包。

本轮源码整理未运行全仓测试、真实OCR/模型调用或完整业务审核。实际打包检查及限制以 `MANIFEST.sha256`、`EXCLUSIONS.txt` 和启动指南为准。
