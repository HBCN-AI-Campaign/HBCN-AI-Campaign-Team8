# 知识库服务

独立Python HTTP服务，提供资料入库、原文、向量/词法检索和带来源的问答。正常配置使用PostgreSQL/pgvector，原件目录与索引需一起持久化。不得把SQLite隔离测试或旧本机库存当作部署数据。

- [统一启动指南](../启动方法.md)
- [API契约](API_CONTRACT.md)
- [接入指南](INTEGRATION.md)
- [结构化模型适配](machine-runtime/README.md)
- [独立检索工作台](ui/README.md)

本服务与业务后端使用独立venv、schema和服务令牌。共享库和个人库使用独立实例/命名空间：个人实例设置RAG_PERSONAL_NAMESPACES_ENABLED=true，backend通过ASSISTANT_PERSONAL_RAG_BASE_URL/TOKEN配置；不得将个人实例误设为公共库。RAG_RUNTIME_MODE应与调用运行时协议匹配，legacy和structured不可随意替换。

历史专项规划、实验及验收记录未随主源码包附带；当前接口按源码与实际服务契约验证。存活检查不代表Embedding、模型、数据库及真实查询已全部通过。
