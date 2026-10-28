"""字段采信策略：什么情况下模型给的值可以直接落表，什么情况必须留给人。

肖瑶 2026-10-28 的口径（两次收敛后的最终版）：
"只要符合逻辑，都可以先落，毕竟落完如果不正确，对比也能够发现。"
"日期、币种这类基础字段，大模型判断下来合理就直接落表，不用人工确认，人还能改。"

所以**不再按字段类别区分**——借款人、条款、金额、日期一律先落表。判断标准只有一条：
**这个值本身站不站得住**。站得住 = 原文里能核到、格式能过、没有互相矛盾。
站不住的才留人工，因为那种情况下落表只会污染后续核对。

留人工的四种情形：
- 取值为空                 没有值可落
- 取值冲突                 同一字段有多个不同候选，系统不该替业务选
- 值本身可疑               见 HARD_BLOCK_ISSUES
- 勾选/划线语义未核实      需要看原图像素（2026-10-28 已授权开启，qwen3.8-flash）

落表的代价已经被接受：值错了会被下游规则和跨单据比对发现（金额、期限、主体、日期
在不同单据里互相印证），比"什么都不落、全靠人填"效率高。
"""

# 预留：以后若要把个别字段单独拎出来强制人工，写在这里即可。
ALWAYS_REVIEW_KEYS = frozenset()

# 值本身可疑 —— 出现任何一条都不自动采信。这些都不是"定位不精确"，而是"值可能不对"。
HARD_BLOCK_ISSUES = frozenset({
    "VALUE_SOURCE_MISMATCH",          # 识别值与原文对不上
    "LABEL_TEXT_NOT_VALUE",           # 取到的是表格提示语而非填写内容
    "RAW_VALUE_NOT_GROUNDED",         # 原文里根本找不到这个值
    "INVALID_EVIDENCE_COORDINATES",    # 坐标非法
    "VISUAL_AMBIGUOUS",               # 原件标记不清
    "SELECTION_NOT_CONFIRMED",        # 勾选状态未能确认
    "VISUAL_UNSELECTED",              # 该选项是未选中的印刷项，不能当答案
    "VISUAL_DELETED",                 # 该选项被划掉/删除，不能当答案
    "VISUAL_REVIEW_REQUIRED",         # 勾选类字段还没做像素核实
    "ROW_CELL_NOT_GROUNDED",          # 明细行单元格值不在原文
    "ROW_EVIDENCE_MISSING",           # 明细行缺原文依据
    "ROW_VALUE_SOURCE_MISMATCH",      # 明细行值与原文不一致
    "LIST_ITEM_NOT_GROUNDED",         # 列表成员不在原文
    "NOT_FOUND",                      # 明确未识别到
    # 编号类：OCR 把编号和紧随其后的字段粘成一段（PI-2023-8843Währung: USD）。
    # 这时"值"可能只是更长串的前缀，属于值本身不确定，必须等盲读像素复核，
    # 不能因为"先落表再说"就落一个可能被截断的合同号/发票号。
    "IDENTIFIER_SOURCE_INCOMPLETE",
    "IDENTIFIER_CORRECTION_NOT_ELIGIBLE",
})

# 说明：以下情况**不**再拦落表——定位不精确不影响值本身
#   EVIDENCE_BBOX_MISSING / EVIDENCE_REBOUND / EVIDENCE_SPANS_MULTIPLE_PAGES
#   GROUNDED_LOOSE / GROUNDED_SEGMENTS
#   LOW_OCR_SCORE（分数低但值在原文里，落表后由跨单据比对兜住）
# 但勾选类字段例外，见下。

# 勾选类字段的低分不同性质：文本字段低分仍能在原文里核到字，勾选字段低分意味着
# "这一项到底勾没勾"没看清——落错就是把没勾的期限/利率当成了事实。
CHOICE_HARD_BLOCK_ISSUES = frozenset({"LOW_OCR_SCORE"})

AUTO_ADOPTION_BASIS = "auto_basic_field"


def is_auto_field(spec: dict) -> bool:
    """该字段是否采用"先落表"策略（当前为全部，除 ALWAYS_REVIEW_KEYS）。"""
    return spec.get("key") not in ALWAYS_REVIEW_KEYS


def auto_accept(spec: dict, candidate: dict) -> bool:
    """候选值是否可以不经人工确认直接成为工作值。"""
    if not is_auto_field(spec):
        return False
    issues = set(candidate.get("issues") or [])
    if issues & HARD_BLOCK_ISSUES:
        return False
    if spec.get("choices") and issues & CHOICE_HARD_BLOCK_ISSUES:
        return False
    return True


def policy_summary() -> dict:
    """给前端/排查用的策略说明。"""
    return {
        "mode": "adopt_unless_suspect",
        "adoption_basis": AUTO_ADOPTION_BASIS,
        "always_review_keys": sorted(ALWAYS_REVIEW_KEYS),
        "hard_block_issues": sorted(HARD_BLOCK_ISSUES),
        "choice_hard_block_issues": sorted(CHOICE_HARD_BLOCK_ISSUES),
    }
