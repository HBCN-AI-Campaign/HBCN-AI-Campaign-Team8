"""The single-finding endpoint returns a short opinion, not an essay."""
import re


SHORT_ADVICE_INSTRUCTIONS = (
    "只输出1～2句话，总长不超过240个字符（含引用）。"
    "第一句直接写发现的问题或证据缺口，第二句写审核人下一步应做什么。"
    "保留对应[E1]等原文证据引用；不列标题、列表、章节，不复述整条规则。"
    "不要输出分析过程，不把参考建议写成已批准或已核验。"
)


def short_advice(answer):
    """Reject an oversized result intact; never cut facts or citations mid-text."""
    if not isinstance(answer, str):
        return None
    answer = answer.strip()
    if not answer or len(answer) > 240:
        return None
    if re.search(r"(?m)^\s*(?:#{1,6}\s|[-*]\s|\d+[.)、]\s*)", answer):
        return None
    sentences = [part for part in re.split(r"[。！？!?]+|\.(?=\s|$)", answer) if part.strip()]
    # Citation markers following punctuation belong to the preceding sentence.
    sentences = [part for part in sentences if re.sub(r"\[E\d+\]", "", part).strip()]
    return answer if len(sentences) <= 2 else None
