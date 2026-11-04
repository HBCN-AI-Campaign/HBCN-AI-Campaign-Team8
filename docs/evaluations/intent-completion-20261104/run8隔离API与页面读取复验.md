# run8 隔离 API 与页面读取复验（2026-11-04）

本轮读取已保存的 run8，不执行新 C1、模型或 OCR，不改产品源码或业务数据。结果限定为：API、过程 HTML、页面42行值及首个PDF高亮核对完成；EML实际下载未完成，不代表完整业务闭环通过。

- B 主件 SHA256 `49c6f9573c007a82996858b4bb9df39c31dfc7b0cb8bdec9297ff728d73a2f4e`；独立 PG 版本 companion `30e8a7edaf69120e723fb1a8f23d54727d89964d66e0d5000042082bb48afb49`。真实 run8/input/规则/production binding 相符。
- 15项有界HTTP读取中，登录、health/meta、任务、结果、审核、过程HTML及7PDF成功；最终报告实际409，符合未归档状态。7PDF原字节hash相符。
- API42行值、提醒、needs_review、来源及55引用（其中53真实BBox）与主件一致。API `decision_model.calls` **键缺失/接口未提供**，仅证明status=pending；显式calls=[]来自独立PG主件，不用默认空数组替代。
- 过程HTML版本meta同companion；字段表以转义JSON展示条款，标准HTML解析后json.loads得到全部42行，逐值一致。原读取器因calls键缺失中断，所有响应保留，离线补验未重发15项。首版补验对JSON引号/换行及meta名称的处理误报已纠正并保留初版，不算产品缺失。
- 浏览器实际显示审核批次8和规则快照；展开42行共126个输入，与主件逐字一致，needs_review及原提醒保留。“定位原文”显示第28/45页，首框与保存BBox换算CSS误差小于0.001px。其余52框未逐个点击，页面未核实55引用逐项选择，不声称全部定位验收。
- API采集与页面并行期间，隔离harness单连接池出现30秒QueuePool超时。采集结束后各一次刷新任务与当前审核，页面恢复；未调池配置。首次启动还读到历史恢复失败件，后按架构师既有内存适配接真实成功resume（SHA c716122…253c8），旧失败与成功件均保留，未重做恢复。
- EML按钮真实点击一次，等待下载事件20秒超时；控制台无错误，默认Downloads未见本轮新EML。内部下载页被浏览器URL安全策略拒绝，未绕过。未直接观测Blob/回调的anchor点击，未取得实际新文件，因此EML headers尚未核，不据超时断言业务bug。未生成离线邮件、未发送邮件。

私有证据统一位于 `C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/qa-01a1a0f4/new-run-readonly-ui-prep-20261104-v2/capture-run8-resumed/`：run8-review、run8-artifact-manifest、validate_saved_run8.py、saved-response-checks-v2、页面DOM/输入/坐标/截图、EML诊断及cleanup。原reader失败、首次启动失败和并发错误留存。

自有API、前端及子进程已清理，8017/5187无监听；自建浏览器标签已关闭。主站5173/8001、原18件包、固定320、B原件及旧证据未改。本轮收费调用0。

下载能力补记：本轮已读的浏览器文档明确支持 `tab.playwright.waitForEvent("download")`（点击前调用），事件对象以 `.path()` 返回真实下载文件路径；本次确按此接口先等事件再点击，但20秒内无事件，因此未到path。文档另有locator.downloadMedia，仅针对匹配的媒体/文件链接；本页为生成Blob的按钮，未发现可供该接口使用的实际链接，未猜URL。文档未列saveAs，未使用。可观察证据只有按钮点击成功返回、点击后active、#8草稿与截图、无console错误及事件超时；没有直接观察Blob创建、anchor触发或实际文件保存，不能据此区分工具事件缺口与产品/浏览器行为，不改产品迎合自动化。
