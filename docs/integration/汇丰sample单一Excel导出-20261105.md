# 汇丰sample单一Excel导出（2026-11-05）

本轮仅收敛工作台导出入口及材料明细Excel。共享脏 `lfc` 上原有状态、布局、关联等修改保留；未提交、推送、部署或操作运行服务。TaskObjectView导出段已保存并释放写权，后续关联改动由解析会话接续。

## 原模板、现实现和修后对应

原件：`D:/Edge Downloads/AI 跨境探讨.pptx` 第2页嵌入文件；原样提取的 `D:/Edge Downloads/AI跨境探讨-嵌入文件/Microsoft_Excel_Worksheet.xlsx`。本轮只读核对工作簿并渲染左右两部分，未修改原件。

| 项目 | 原模板／本轮前实现 | 本轮结果 |
|---|---|---|
| 工作表 | 模板单sheet；现实现也是单sheet | 保留单张“支持性材料明细”，不增加审核报告或技术统计表 |
| 列组 | B:D提款、E:H支付、I:P合同、Q:X订单、Y:AG发票、AH评论 | 保持列位置；A为空白边距，删除额外“支付组／材料标识”列内容 |
| 表头 | 模板前两行；现实现前四行额外说明、第五六行表头 | 恢复两行表头，数据从第3行开始；不再写顶部版本说明和表后全案／合规审核段落 |
| 订单U/V/W | 模板“单价／金额／总额”与数据错位 | 按数据含义保留“币种／单价／总额”，X为使用金额 |
| 支付与评论 | 模板首行填支付信息，评论可跨货品行合并 | 每笔支付一段当前真实摘要；必要关联缺口直接随该段说明。长评论跨组内行合并并分配行高，避免单行409磅上限截断 |
| 货品、金额 | 原实现已按保存关联展开材料／货品、不做笛卡尔积 | 保留；没有明确使用金额就留空，明确零值保留；无分摊公式、自动求和或样例值 |
| 未归属材料 | 旧版通过A列和表尾说明标记 | 在业务材料行AH说明未明确对应支付；未关联提款独立列出，不猜第一合同／支付归属；运单报关单不加整组列 |
| 版本 | 当前材料与旧审核不一致时不得套旧评论 | 沿用摘要同版判断；未审／旧审直接说明，未审不新增下载条件。服务端文件名和页脚保留轻量版本状态 |
| 页面入口 | Excel按钮旁省略号含三个报告菜单及报告预览弹窗 | 页头只保留直接“导出 Excel”，仍调用原 `downloadSupportingMaterialsExcel(code)`；选中材料不改变整案导出范围。后台报告接口／审计保留 |

## 最小代码范围

- `code/backend/app/supporting_export.py`：只调整上述布局、可见关联说明和长评论行高，复用工作值、已保存关联及 `build_review_summary`，没有模型调用。
- `code/backend/app/routers/supporting_export.py`：下载文件名补充当前审核／当前材料未审状态；原鉴权、只读接口保持。
- `code/frontend/src/views/TaskObjectView.tsx`：删除Dropdown报告菜单、失去消费者的报告下载／预览函数、弹窗及状态；保留其他仍使用的Modal、axios、归档及审核逻辑。旧报告可用性提示改为材料／评论状态提示。
- `code/backend/tests/test_supporting_export.py`：调整既有5项检查的业务单元格位置、单sheet／空A列及可见归属说明断言；未扩新测试框架。

## 必要检查与实物

私有目录：`E:/HBCN_QA/hsbc-sample-export-20261105/`。

- 既有5项导出检查：隔离SQLite／FastAPI测试客户端，检查字段与货品、零值／空值、共享引用不分摊、旧审核不冒充当前、权限及下载不写业务记录。属于隔离合成检查，不是正常服务下载。
- TaskObjectView定向TypeScript检查：目标文件0错误，直接Excel入口1处、报告菜单／预览消费者已清。依赖 `src/assistant/collaboration.ts` 的数组 `.at()` 与当前TS lib存在1项诊断，另存 `frontend-check.json`；不修改该独立文件，不能称全项目构建通过。
- 真实样张：`汇丰材料明细_真实快照样张.xlsx`，仅从已保存 `scoped-final-task-detail.private.json` 和 `scoped-final-audit.private.json` 隔离投影；run10，7份材料、1笔支付。输出单sheet、两行表头及2行材料，共4行、业务列B:AH；完整支付摘要与保存快照逐字核对一致（另附必要的关联说明），无公式，使用金额未推算。
- `sample-check.json` 保存上述对照结果、样张及两份输入的SHA256；`sample-left.png`／`sample-right.png`用于实物布局核对。代码读改前副本私有保留，用于区分本轮改动与原有dirty，不用于覆盖共享工作区。

最终视觉复核：左右范围均已查看。列组、表头、金额与货品行正常；长支付评论完整显示在AH3:AH4合并区内，没有另建报告区域。为完整保留现有较长摘要，组内两行相应增高；没有缩小工作簿字体或截断评论。最终5项隔离检查全部通过，`git diff --check`通过（仅LF/CRLF提示）。

## 网站实际加载与单次下载（20:10完成）

架构师授权唯一窗口后，只读再次精确核对原API launcher12540/实际Python3324均执行原site-current.py，且uvicorn.run未启用reload。此时四路审核尚无产品代码改动，不存在半写入源码；仅停止上述API，沿原venv、绝对脚本`C:/Users/28462/AppData/Local/HBCN/dev-pg-20261030/personal-rag-20261031/site-current.py`、Hidden、同配置启动一次。新launcher10052、实际API11364，日志确认8001启动完成。未改env，worker/runtime/Vite/隧道均未动，没有审核/refresh/retry、模型/OCR或额外DB探针。

复用既有正常maker登录，仅一次经5173原路由GET `/api/tasks/2026-0003/supporting-materials.xlsx`。HTTP200，66.219秒、8916字节；返回名`材料明细-2026-0003-当前审核-10.xlsx`、X-Review-Is-Current=true。响应原始字节存`E:/HBCN_QA/hsbc-sample-export-20261105/网站实际导出.xlsx`，SHA256=`fca642817bb391d6f082e1bfb78845eef947a63e1c0b84275070baef83dc7438`。慢请求等待原响应，无并发探针或重复GET，没有抓全案审计。

对该实际响应用bundled Python/openpyxl只读核对：单sheet“支持性材料明细”，4行34列；前两行表头、数据从第3行开始，A列全空、业务打印区B1:AH4。B:D提款、E:H支付沿模板各列纵向合并；I:P合同、Q:X订单、Y:AG发票，AH为AI Comment。支付评论1962字符保留于AH3:AH4，无公式/顶部技术说明/额外报告sheet。最初检查误把范围组名称“提款”当B1文字，实际B1为“提款日期”；修正断言后同一文件离线通过，未因此重新下载或改源码。

证据：api-before-reload.private.json、api-reload.private.json、api-reload.*.log、website-download.private.json、website-workbook-check.json，均在上述私有目录。此次证明新版API已加载并经网站代理真实下载；未操作浏览器点击，不能称浏览器视觉验收或新审核结果生成。原样张视觉核对仍属上节既有证据。本窗口已释放。

初次隔离样张阶段（历史，正式下载已由上节补齐）：未访问正常数据库、模型、OCR、队列或benchmark；未操作服务或重启。当时未执行真实页面及一次正式API下载，不能把隔离样张视为运行中API已加载新版。运行服务是否reload及正式页面单次下载由架构师统一协调。样张保留保存快照中真实的旧疑点，不因本轮改Excel而改变审核结论；真实长评论需要较高行高，未用AI重写或缩短。

## run11同版实际下载复核（21:29完成）

架构师释放服务／HTTP窗口后，复用上节既有正常maker登录与5173代理路径，仅执行一次GET `/api/tasks/2026-0003/supporting-materials.xlsx`。未重启或修改服务、API、worker、账号权限，未调用模型／OCR，未另取数据库或全案HTTP快照；对照输入直接读取已保存的`four-workers-real-final-audit.private.json`与同前缀`task-detail.private.json`。

- HTTP200，44.422秒，8668字节；响应文件名`材料明细-2026-0003-当前审核-11.xlsx`，`X-Review-Is-Current=true`。原始响应另存`E:/HBCN_QA/hsbc-sample-export-20261105/网站实际导出-run11.xlsx`，未覆盖run10。
- SHA256：`4ebe61bec9a7108e185639bb9946fc4cc9b703a56e427ff2dee2fd4bc4e478cb`。
- bundled Python／openpyxl只读检查通过：1张“支持性材料明细”，4行34列，A列为空白边距，业务列B:AH、两行表头及既有列组不变，打印区B1:AH4，无公式，无额外报告sheet或全案／合规段落。
- 保存回执确认task `2026-0003`、run11为当前版本、审核输入与当前材料摘要一致。1笔支付仅有1段AI Comment，位于AH3:AH4；其中1486字支付摘要与run11保存的`review_summary.sections[payment:15].message`逐字一致且只出现一次，评论总长1722字，后接既有材料关联说明，没有AI重写或截断。本检查证明导出绑定run11，不代表重新执行或独立认可全部审核结论。
- run10原文件SHA256仍为`fca642817bb391d6f082e1bfb78845eef947a63e1c0b84275070baef83dc7438`，保持原样。

本轮证据同目录：`website-run11-download.private.json`记录HTTP、耗时、响应头及SHA；`website-run11-workbook-check.private.json`记录结构、逐支付摘要比对和两份保存输入的SHA。仅该单次正常HTTP下载与离线内容核对通过，未新做浏览器点击或视觉验收；产品代码未改，窗口已释放。
