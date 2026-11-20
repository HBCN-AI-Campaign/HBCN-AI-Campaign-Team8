# 境外贷款单据智能审核平台

境外贷款单据智能审核 Demo：经办人提交单据，平台解析字段与原文来源，按规则和 AI 生成审核依据，审核人查看风险、原件和结论。

## 从哪里开始

- [六模块地图](code/README.md)
- [唯一复现与启动指南](code/启动方法.md)
- [提交说明、版本和验收边界](SUBMISSION.md)
- [当前文档索引](docs/README.md)

前端、FastAPI业务服务、Python助手SDK、Bun/OpenCode助手运行时、独立Python/PostgreSQL知识库服务，以及备用PaddleOCR服务是不同进程，需分别配置启动。

## 验收边界

源码包不附数据库、账号密钥、知识库索引或真实业务材料。代码可读不代表外部模型、OCR、数据库、规则结果或端到端业务已在评审环境通过。提交版本与本次已发布 Preview 前端版本对应；Preview后台可能运行此前版本，详见 `SUBMISSION.md`。
