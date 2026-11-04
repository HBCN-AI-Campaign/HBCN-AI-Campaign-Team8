# AI助手 Skill 与专家协作后端实施记录

更新时间：2026-10-31  
范围：本地 `lfc`；后端 Skill、专家协作、权限与 SDK 指令绑定。未提交、未推送、未部署。

## 实施前基线核对

- 项目内 Skill 从 `code/assistant-runtime/.opencode/skills/*/SKILL.md` 读取；个人 Skill 以带 YAML frontmatter 的指令文档持久化在 `AssistantCustomSkill`，并使用 `revision` 做并发更新检查。
- `GET /skill-library`、项目 Skill 安装/卸载、个人 Skill CRUD 位于已挂入 `/api/assistant/v1` 的 `assistant_collaboration` 路由。`GET /skills` 由助手主路由提供，用于会话选择器。
- 当前助手发起请求时，`skill_id` 会解析为指令并附到现有 SDK system instructions，因此已有真实指令绑定；但项目 Skill 当前执行时直接读取目录最新版，没有用用户已安装的 `version/content_hash` 快照。步骤记录只有 ID/名称，没有版本或哈希，个人 Skill 的 CRUD/安装删除也没有对应审计事件。
- 前端 `collaboration.ts` 另调用 `/skills` 下的个人 Skill CRUD；后端存在同名 `routers/assistant_skills.py`，但它未被主路由挂载，且按 `AssistantCustomSkill` 不存在的字段构造记录，不能作为可用实现。此处存在两套不一致的个人 Skill API。
- 专家目录、本人资料、会话成员邀请/撤销、消息作者、讨论事件、运行权限与成员审计已存在。目录结果来自真实审核员账号和本人资料；邀请前校验目标用户对关联任务的访问权；未邀请成员不能读取会话。

## 冻结前候选记录（已由下方冻结契约覆盖）

前端 API 文件由 AI 助手开发调研会话单独维护。以下保留实施前的建议和等待点；最终执行以“已冻结契约”和“实施结果”为准。

1. 保留 `GET /skills` 作为当前用户可选择 Skill 的列表；`GET /skill-library` 作为完整目录/安装状态。
2. 项目 Skill 使用 `PUT/DELETE /skill-library/{skill_id}` 安装/卸载；个人 Skill CRUD 统一使用 `/skill-library/custom`，移除前端对未挂载 `/skills` CRUD 的依赖。个人新增、详情、编辑、删除的现有请求/响应字段与 `expected_revision` 保持不变。
3. `/runs` 的 `skill_id` 仍是实际选择入口；项目 Skill 与个人 Skill 均在本轮实际加载时记录所用版本和内容哈希。原型中“收藏”和“使用此技能”独立，未收藏不阻止选择；收藏版本/hash 用于提示更新，不增加安装前置。不存在或无权访问的技能使用现有 404。
4. 在现有运行步骤/调用记录中附加 `skill_id`、名称、版本、内容哈希和来源类型，不增加 SDK 或 Agent。技能指引仍按非可信业务补充内容处理，不能扩权或覆盖系统规则。
5. 讨论与协作继续复用现有 `/experts`、`/sessions/{id}/members`、`/messages`、`/events` 与审计模型，不向真实人员发外部通知。

## 实施边界与验证

- 源码改动仅限 `assistant_skills.py`、`assistant_collaboration.py`、`assistant_models.py`、`assistant_schemas.py`、已挂载的协作路由及确有必要的独立迁移/测试。旧的未挂载路由是否删除，待接口负责人确认并核对引用后决定。
- 不修改共享 `assistant_service.py` 或 `code/assistant-runtime/src/index.ts`，直至架构评测已冻结自己的运行副本并完成交接；不调用共享模型 Key。
- 先用离线测试验证 Skill 版本/hash 绑定、安装状态、个人隔离与 revision 冲突，以及真实账号权限、成员撤销、讨论留痕。迁移先只检查脚本与隔离测试库，不操作共享 RDS。
- 前端确认后更新本记录的接口冻结结果，再开始实现；真实 SDK 调用、双账号浏览器操作和云数据库迁移留待获准的错峰验收。

## 状态

前端负责人已在 `接口与实施记录.md` 及会话交接中确认个人 CRUD 统一 `/skill-library/custom`，并确认邀请即授权加入。现在依下列冻结契约实施；收费模型调用仍待评测释放窗口。

## 已冻结契约

- `GET /skills` 与 `GET /skill-library` 增补 `category: office|review`、`order: number`、`reference_url: string|null`；保留 `editable`，不引入 `can_edit` 别名。
- `POST /skill-library/custom` 与 `PUT .../{id}` 沿用现有字段；PUT 要求 `expected_revision`。`DELETE .../{id}?expected_revision=n` 要求当前版本，缺参 422，过期 409，越权 404。
- 新增 `GET /skill-library/{id}` 返回公共技能字段及 `instructions`；新增 `GET /skill-library/{id}/export` 返回 `{filename,content}`。两者均支持当前用户可见的个人和内置 Skill；静态 custom 路由先注册。
- 收藏与使用独立，未收藏仍可选用；本轮实际加载的指令算 SHA-256，step 附 `skill_id/version/content_hash/source`，source 为 `project|personal`，详情文字显示版本。公共 step 和历史消息使用既有 JSON 持久字段。
- `members_changed` 附 `action: joined|removed`、`subject_id`、`subject_name`、`actor_id`、`created_at`（UTC ISO）；事件外层保留 id/run_id/event。会话详情新增 `membership_events`，只取不超过 `event_cursor` 的已持久化新格式事件，按 ID 升序。旧的无身份事件不补造历史事实。
- 不新增 pending/accept 流程；邀请即授权成员加入。头像/邀请/移出结果必须来自真实成员与事件。
- 以上 DTO/事件/step 复用既有表与 JSON 字段，不需要 DDL 或新迁移；不改共享 RDS。不启动/重启站点，不提交或部署。
- 源码冻结阶段先等评测确认隔离；后续评测已释放，最小 runtime 提示改动见实施结果，评测进程始终未操作。

## 实施结果（代码已接入，尚非真实模型/浏览器通过）

- 新增通用详情/导出及个人删除的原子版本检查；删除本人技能会清理收藏，历史消息/版本 trace 保留。移除未挂载且字段不兼容的旧 `routers/assistant_skills.py`，不再保留两套 CRUD。
- 内置和本人技能均可收藏/取消收藏；目录 `installed` 来自真实用户收藏记录，修改后 `update_available` 比较真实版本及指令 SHA-256，不将所有个人技能伪标为已收藏。
- 五个正式办公 Skill 位于 `code/backend/assistant-skills`，顺序为术语解释、商务翻译、摘要、润色、纪要。已有审核目录保持只读；两个发布目录仍复用同一 YAML Skill 解析器。字段 category/order/reference_url 来自实际目录元数据，默认审核类及空引用URL，不编造上游来源。
- 本轮实际加载的指令用于生成 SDK 请求和公开 step 指纹；个人/项目来源、版本、SHA-256 随最终消息持久化。已删除的选定技能不静默退回普通聊天。无任务的办公技能答复不强加贷款终审批注；任务/审核问答保留权限提醒。
- 成员加入/移出采用真实账号名字生成持久事件，刷新只恢复有真实身份字段的新格式事件；旧的无身份事件保持历史缺口，不猜测补全。
- RAG 按服务器身份接线：仅未关联任务、创建者本人且未共享的会话用个人 namespace；关联任务会话统一公共规则库。legacy stream 与 runs 使用相同固定任务语义，防止先检索个人内容、后绑定任务分享历史。服务端 rag_user_id 不进入 SDK 请求；检索源的 document_id/chunk_id/source_url/reader_url 保留到最终引用。该契约已由 RAG 会话确认。
- 评测负责人先确认私有 frozen runtime 不读取 `assistant_service.py`，随后明确 ALL MODEL CALLS ENDED 并停止私有 runtime。本轮才修改现有聊天 agent 的 description 和用途 system 句，允许五项办公任务；business agent、工具权限、模型和 `.opencode` 未变。未重启任何服务，真实模型调用窗口交集成负责人统一安排。
- 已从实际注册路由生成 OpenAPI 基线，并更正 V1 文档旧 CRUD 路径和字段说明。既有 `assistant_001/002` 仍是所需迁移，无新增迁移。

## 离线基线（实施前）

- 本机后端虚拟环境没有 pytest；使用项目现有 unittest 用例，不为此安装依赖。
- 首次 unittest 导入因缺少 `BUSINESS_EXECUTION_MODE=isolated_test` 被 SQLite 保护规则拒绝。仅对测试子进程设置该环境变量后重跑，不改变站点配置。
- 命令：`python -m unittest tests.test_assistant_collaboration tests.test_assistant_skills`，隔离 SQLite + 真实 JWT/API，外部模型由现有用例替换；未调用共享模型服务。
- 27 项测试中，22 项通过，4 项失败、1 项错误。失败集中在 Skill 独立套件：`POST /skills` 返回 405，`GET /skills` 结果缺少旧套件期待的 `can_edit`（实际为 `editable`）。该基线证明两套契约不一致，不能作为新实现验收结果。
- QA 已收到当前可用路由、revision/404/409 口径及上述基线；新契约交付后再进行独立验证。
- 额外契约待定：当前邀请即创建成员并授予会话权限（返回 `joined:true`），没有 pending/accept。前端负责人需结合已认可原型冻结“直接加入”或“待接受”语义，后者才需要新增状态及迁移，不能伪造专家已接受。
- 现有 `assistant_001`、`assistant_002` 在隔离内存 SQLite 应用后，插入旧账号、会话和个人技能，再重复应用两份迁移；断言这三类记录仍在、原内容未变，检查通过。此结果只证明该隔离场景的幂等性/数据保留，不代表目标 PostgreSQL 已迁移。

## 最终离线交付与待验收

- 最终 8 个模块共 **101 项、0 失败、0 错误、0 跳过**。使用隔离 SQLite、实际 JWT/API/持久表与 MockTransport/外部模型替身，真实收费模型调用数为 0。完整用例名及回执见 `backend-offline-tests.txt`、机器摘要见 `backend-offline-summary.json`。曾出现的测试旧 patch 名和本轮新测试的双重 AsyncClient 上下文错误已修正；最后一轮才是交付结果。
- runtime TypeScript 使用 `node node_modules/typescript/bin/tsc --noEmit` 检查通过。PATH 中没有 bun，因此未声称 bun test/build 通过，也未启动 runtime。
- 实际技能调用绑定验证既覆盖个人编辑后的指令版本，也覆盖未收藏的内置办公技能；请求加载指令与持久 step 的 SHA-256 一致。个人收藏更新提示使用真实编辑后的版本验证，未靠伪造成功响应。
- RAG 离线链路覆盖服务端身份选择、无任务会话禁止后续绑定共享任务、未配置公共服务时仍能走个人配置，以及进入 SDK 请求时不含 rag_user_id/context。引用 locator 经检索适配、SDK HTTP 适配及最终 citation 保留。
- **已知既有基线缺口**：`tests/test_assistant_evidence.py` 导入 `_attach_task_document_locations/_safe_task_pdf_file/_task_pdf_is_available`，但当前实现和 HEAD 都没有这些函数，整模块无法导入。这一套未计入 101 项，不记通过；新增 RAG 来源链路由独立 `test_assistant_rag_context.py` 覆盖。任务 PDF 定位不在本轮宣称已验证的能力中，已交 QA 核对。
- 所有变更文件及 SHA-256、删除项、既有迁移哈希见 `backend-handoff.json`；它是本轮交接快照，不替代集成后的重新核对。未修改模型配置、凭证、云端数据或主站进程，未提交/推送。
- **仍待集成/独立验收**：由前端负责人统一启动本地后端及 runtime，核对目标个人开发库/schema 与既有迁移；QA 使用两个获准审核员和一个无邀请身份操作页面，验证新旧页面恢复/权限，错峰执行 SK03/EX02 真 SDK 请求。真实模型使用、token/费用、调用来源、浏览器截图由实际验收方记录，离线结果不替代这些证据。
