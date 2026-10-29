"""版本标识：让本地测试页面能看出当前跑的是哪一版解析逻辑。

规则：每次对解析/落表逻辑做可感知的改动就递增 PARSE_ENGINE_VERSION，
并在 PARSE_ENGINE_CHANGELOG 里留一行说明，前端顶栏会显示这个号。
"""

APP_VERSION = "lfc-parse-2.6.1"
PARSE_ENGINE_VERSION = "2.6.1"

PARSE_ENGINE_CHANGELOG = {
    "2.6.1": "合入 xy 2.6 并保留 lfc 空OCR视觉兜底；缓存和候选预填保留冲突提醒，工作值与核实状态分离",
    "2.6.0": "开启原件图像核实（qwen3.8-flash）：勾选项可看原件判断；同时补回三处放宽口径的漏洞——编号粘连/勾选低分必须先复核，视觉重读不再被误跳过",
    "2.5.0": "采信口径放宽到全部字段：只要值站得住就先落表（冲突/空值/勾选未核实仍交人工）",
    "2.4.0": "基础字段（日期/币种/金额/数量/账号/编号）直接落表，不再逐个人工确认；复杂字段仍人工核实",
    "2.3.0": "OCR 改为逐页上报真实进度（长文档不再停在最后一页假死）；解析失败时显示具体原因",
    "2.2.0": "拒绝表单标签当值（如「利率:按以下第(iii)项计算:」），避免噪声落表",
    "2.1.0": "证据反查定位 + 原文恢复取值 + 分段/模糊 grounding",
    "2.0.1": "候选预填兜底：AI 未确认但有可用候选时写入工作值（待核实）",
    "2.0.0": "修复 ParsedField.confidence 序列化崩溃",
}


def meta() -> dict:
    return {
        "app_version": APP_VERSION,
        "parse_engine_version": PARSE_ENGINE_VERSION,
        "parse_engine_changelog": PARSE_ENGINE_CHANGELOG,
    }
