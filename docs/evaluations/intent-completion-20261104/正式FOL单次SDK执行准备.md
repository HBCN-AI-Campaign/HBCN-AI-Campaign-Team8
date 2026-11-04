# 正式FOL单次SDK执行准备（2026-11-04）

状态：仅准备，已交可审阅执行包；服务启动0、真实SDK操作0、PG连接0。真实FOL抽取、保存和UI均未验收。根会话要求先核最终脚本及hash，本轮没有越过该执行门槛。

独占包：`C:/Users/28462/AppData/Local/HBCN/intent-completion-20261104/qa-01a1a0f4/formal-fol-sdk-execution-prep-20261104-v1/`。

| 文件 | SHA256 |
| --- | --- |
| execution-package.private.json（27件） | `96ac7406600f3eac0491c1d1684e015500b0959ecc6e71c323af49be710d0a81` |
| frozen.py | `b326a0ef1de71696fa9bec9bebb0bfa19f2bb6d83d7bd8468142b08e03ccbf35` |
| run_once.py | `b5d6be966ffa9b66e8d6264873f84bdcb5c2f59dd643a08bb6ce4e5a42abcae1` |
| execute_once.py | `ad6682595e1d80920aeebf052140eae5a023ef7f175ae6074dbfca1128b449f8` |
| launch_runtime.py | `c278dc3803ba5ed1ac2f7f79fffe50665c9d2ef6891a88ebe8ca70d1b63d3ba2` |
| processes.py | `19be7c627c0c4c8df97a7d4f6950c33d352d4a6e785ab06a136a681ec649811f` |
| stop_owned.py | `bd83ab3bcb21fb465a246eb2b15d58de80562daaf018c90e4ba1a38ad1e2531b` |

固定原formal19包manifest `e7a8106adc083069a2acb77444e76f81d9effca4aea4bd7cbcf28145f98d184e`、固定私有320/v3 manifest `a290b3f433cc5e4ff2104f96dbb95e654c8d842e84614fc5b50ac03d1bea2827`及已审待保存执行器 `c01a4877f5226209130d51e6adce25b64bc1aaf58eec3af7024e7936f2196037`重新核对保持。原19、common、consume_saved、320源码、旧结果及共享索引未改；没有接入ROOT当前v4。

## 已完成离线核对

生产私有pipeline/adapter单项捕获：22个app模块均来自固定320。目标task2/doc3 `FACILITY_LETTER-01:facility_terms`，72条已存来源加7页原生文本，共79来源；current_value/value均null、candidates/row_results为空，不读取旧44机器答案或独立预期。实际wire与原19包仅business_request_id更换新nonce，其余逐值一致。

37件runtime文件逐字节从固定320复制到短私有目录；node_modules junction仅连接已安装依赖，34189件依赖清单已冻结，SDK/plugin/core版本均2.0.32。Bun纯resolve确认实际入口位于该已安装node_modules；SDK/core未导入，不创建host。第一次纯resolver使用core根入口失败（该包无根导出），原失败回执保留；按实际SDK导入的core/environment/driver解析后通过。

纯runtime capture提取实际parseRun，调用固定businessPrompt/businessInputInfo：1 pass、14 expect、外部I/O尝试0。模型输入41791字符、提示45752字符，模型view/prompt与原19包逐值一致。未来真实index启动及SDK未验证。

## 配置及执行边界

新包已删除个人RAG映射；AI和公共RAG仅取受控backend.env，业务RAG为已核公共18321。历史assistant-runtime.env仅读runtime认证token；法宝token沿D已核受控ROOT .env来源，只读配置，不加载ROOT源码。旧offline-python-capture为纠偏前历史元数据，当前配置以新offline-final-verification/final-static-review为准。公共18321尚未探测，当前可用性未知；历史个人18322的503不能证明公共端点不可用。本轮不发探测，不将历史失败推为公共服务缺失。inline不禁检索，固定生产工具权限保留，不MCP预热、不猜地址/namespace。

未来唯一入口为本包`run_once.py --execute`，完整命令保存在execution-plan.private.json。持柄隐藏启动，独占日志，最多90秒观察实际listening日志；仅生产adapter的真实readyz核DeepSeek和原120000ms预算，随后POST /runs一次。无外层重试；内部多step及usage据原SSE/trace记录，不能以外层一次声称模型HTTP一次。输出32000、context1000000、concurrency1均不扩大。

launcher及外层持柄操作期限均300秒，正常/异常/超时均finally清理，有界清理可在操作期限后完成。Win32创建身份API逐字复用D已审实现；活root创建身份匹配才扩展后代，退出/复用root只清既捕获身份。清理再次核创建身份；不按端口或名称杀进程。实际OS退出码、剩余身份和8097最终监听回执独立保存。无5173/8001/8017主站操作。

正式出口仅新增原formal包下此前不存在的`real-once/adapter-result.private.json`，保留生产adapter原返回、实际wire、原readyz字节、原SSE、状态/错误/usage及manifest，不挪旧结果、不修补响应。后续consume_saved、评分和PG保存另按真实结果组织，本包不调用PG、OCR、视觉或C1。

I09须在正式FOL真实操作结束、owned进程清理且8097释放后，按根已审独立包串行一次；当前未执行。公共说明新增本文件，未改产品代码、旧证据或其他会话文件。
