# 第八套 run46：SDK窗口修复与真实页面验收（2026-10-27）

## 验收范围与结果

集成分支 `lfc`，源码 `8e544a42f255dbf3174253a56997244ca40da7d3`。独立端口18221/18094/15121，未操作用户5173/8001主站、main或云发布。复用任务2026-0006（task_id=6）的7份PDF/54页及既有解析缓存，本轮0上传、0 OCR，不将本轮称为重新上传解析验收。

单次真实POST开始2026-10-27 11:00:02（本地），耗时685.046秒、HTTP200；run_id=46，created_at=2026-10-27 03:11:27.380720 UTC。40 findings：pass11/fail2/not_applicable5/needs_review22；39业务C1、1解析质量项。GET持久化结果及过程报告均HTTP200，与POST状态一致。

19项FOL字段 attempted/applied=19/19、errors=[]，其余6件没有重新执行字段模型。字段工作值更新不等于人工核实；原PDF路径/哈希未变。之前窗口失败造成的FOL批次0应用已消除。

## 技术链路

14次真实SDK调用（FOL1、规则13批×3）全部正常stop，无结构化结果缺失、无service_error、无invalid_sdk_item、无压缩失败。修复自定义provider遗漏模型上下文上限：按已捆绑SDK目录为指定deepseek-v4.1-flash设置1,000,000上下文，保留项目输出32,000。没有改业务采用阈值或增加Agent。

Jev仍13批全部HTTP400，分类input_too_large。先前真实短请求HTTP200，而真实首批返回detail.error_type=max_tokens_exceeded；因此不是自动触发无法拼出问题格式。当前首批请求138528字符，仍需后续真实减量验证。失败均已由SDK LLM接管，每条规则有结构化结论；21条业务needs_review是模型表达的业务不确定，不能再冒称为结构化技术失败。也不能因此声称Jev问题已解决。

## 真实浏览器验收

使用项目已有Playwright测试依赖和本机Edge，真实登录reviewer后打开任务页面、智能审核Tab、展开E57；页面显示11/2/5/22，与落库一致。点击定位原文后PDF请求200/206，提款指令第2页按真实BBox高亮用途；预览过程报告iframe和下载HTML均成功，报告含任务号、run46及E57。浏览器pageerror为空。只做读取与报告下载，未人工批准或修改业务结果。

## benchmark差异

revised benchmark38项全覆盖，网站额外2项为币种无需相等及承诺文本。19项状态一致，19项不同。不能为了对齐数目覆盖真实结果：支付440593.46 CNY小于提款12000000 CNY、缺口11559406.54 CNY，本轮fail应保留；源规则明确drawdown_date>=today，运行日比提款日晚而fail有依据；利率源规则有agreed-by-lender忽略精确比较例外，本轮pass不能人为增加门槛。详见[源规则核对](set8-run46-source-rule-check-20261027.md)。

确认仍需修正：制裁/法规缺外部核验却判not_applicable，属于状态语义偏差；部分语义核对仍单因质量/冲突标签退人工。下一版只修通用提示，不硬编码本套结论。Jev的依赖投影试验13/13批保守回全量反而扩大输入，未接入；仅数组去重只减0.22%，不算解决。

## 证据及费用口径

本地非提交原始证据目录 `C:/Users/28462/AppData/Local/Temp/hbcn-set8-window-20261027`：before.db、acceptance.db、post-once.json、startup.json、c1-response.json、business-review-get.json、sdk-safe-trace.jsonl、analysis-private.json、browser-checks.json、browser-source.png、browser-report.png及browser-downloaded-report.html。包含业务材料的原始证据不提交Git。

SDK报告：未缓存输入2136662、缓存读取2436096、正文输出28190、reasoning36203 token，14调用，cache_write0。按忙时公开价输入¥2/百万、缓存¥0.2/百万、正文及reasoning输出¥8/百万，暂估¥5.276（仅在这些SDK计数与供应商计费语义一致时成立）；实际租户账单未知，SDK cost_usd=0不可当免费。Jev13次失败的实际计费未知，无搜索/Embedding/OCR新增。

后续提示修正集成后：后端39项定向测试通过；Bun全套17通过/198断言（包含隔离SDK source/release测试）。离线通过不代表下一轮模型效果已通过；尚未完成整项目终审/归档/第9、10套。
