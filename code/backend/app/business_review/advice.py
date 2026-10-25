"""The single-finding endpoint returns a short opinion, not an essay."""
import re


SHORT_ADVICE_INSTRUCTIONS = (
    "只输出1～2句话，总长不超过240个字符（含引用）。"
    "第一句直接写发现的问题或证据缺口，第二句写审核人下一步应做什么。"
    "保留对应[E1]等原文证据引用；不列标题、列表、章节，不复述整条规则。"
    "不要输出分析过程，不把参考建议写成已批准或已核验。"
)


def short_advice(answer):
    """Identify replies that can be displayed directly without a separate preview."""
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


def advice_presentation(answer, finding):
    """Keep the original reply; a fallback preview describes the known finding only."""
    if not isinstance(answer, str) or not answer.strip():
        return {"answer": None, "full_answer": None, "answer_source": None}
    compact = short_advice(answer)
    if compact:
        return {"answer": compact, "full_answer": answer, "answer_source": "ai"}
    # Do not summarize unvalidated model claims or cut off their citations.
    why = str(finding.get("why") or "请查看本项审核原因").strip()
    suggestion = str(finding.get("suggestion") or "请对照原件核实本项依据后重跑").strip()
    preview = f"系统摘要：{why}；下一步：{suggestion}（AI详文可展开）"
    if len(preview) > 240:
        preview = "系统摘要：请查看本项已有审核原因及处理建议，结合原件核实下一步。（AI详文可展开）"
    return {"answer": preview, "full_answer": answer, "answer_source": "system_finding"}
