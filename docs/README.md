# 文档入口

- [系统介绍和模块地图](../README.md)
- [从源码复现与启动](../code/启动方法.md)
- [API与接口时序](integration/接口与时序.md)
- [AI助手接入](ai-assistant/README.md)
- [RAG API契约](../code/rag-service/API_CONTRACT.md)
- [数据库结构参考](../database/ER_diagram.md)：实际表结构以业务模型和迁移为准。

运行代码会按原路径读取少量集成目录JSON，例如规则映射、风险基线和来源上下文；这些JSON必须原位保留。历史计划、执行台账、原型和网站快照是过程记录，不代表当前代码已部署或完整业务验收通过。当前提交与限制见根目录 `SUBMISSION.md`。
