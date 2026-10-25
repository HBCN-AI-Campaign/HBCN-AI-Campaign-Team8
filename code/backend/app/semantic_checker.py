"""语义规则检查器：调用 LLM 进行需要语义理解的规则校验。

用于规则引擎无法直接硬核对、需要语义判断的场景：
- 提款用途是否在 FOL 约定范围内
- 贷款用途与实际标的是否为包含关系
- 标的是否符合 FOL 贷款用途
- 标的是否涉及监管法规（结合 RAG）

调用 OpenCode SDK runtime（与助手共用），返回结构化 RuleResult。
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .config import settings
from .rule_engine.base import DocBundle, RuleResult, Status

logger = logging.getLogger(__name__)


# 语义检查超时（LLM 推理需要更多时间）
SEMANTIC_CHECK_TIMEOUT = 120.0


def _get_first_field(docs: DocBundle, type_code: str, field_key: str) -> str:
    """从 DocBundle 中提取指定类型单据的指定字段值。"""
    items = docs.by_type.get(type_code) or []
    if not items:
        return ""
    return str(items[0].get(field_key) or "").strip()


def _get_all_fields(docs: DocBundle, type_code: str, field_key: str) -> list[str]:
    """从 DocBundle 中提取指定类型所有单据的指定字段值。"""
    items = docs.by_type.get(type_code) or []
    return [str(item.get(field_key) or "").strip() for item in items if item.get(field_key)]


def _call_llm(prompt: str, system: str) -> dict[str, Any] | None:
    """调用 OpenCode SDK runtime，返回 LLM 的 JSON 响应。

    返回格式：{"status": "pass|fail|warn", "why": "...", "suggestion": "..."}
    失败时返回 None。
    """
    if not settings.ASSISTANT_RUNTIME_URL or not settings.ASSISTANT_RUNTIME_TOKEN:
        logger.warning("OpenCode runtime 未配置，无法执行语义检查")
        return None

    try:
        timeout = httpx.Timeout(SEMANTIC_CHECK_TIMEOUT, connect=10.0)
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                f"{settings.ASSISTANT_RUNTIME_URL.rstrip('/')}/runs",
                headers={
                    "Authorization": f"Bearer {settings.ASSISTANT_RUNTIME_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={
                    "message": prompt,
                    "instructions": system,
                    "conversation": [],
                    "evidence": [],
                },
            )
            response.raise_for_status()

            # 解析 SSE 响应，提取最终的 assistant_result
            answer = None
            for line in response.text.split("\n"):
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                if event.get("event") == "assistant_result":
                    answer = event.get("answer")
                    break

            if not answer:
                logger.warning("LLM 未返回有效响应")
                return None

            # 尝试解析 JSON 响应
            # LLM 可能在 JSON 前后有其他文本，尝试提取 JSON 块
            answer = answer.strip()
            if answer.startswith("```"):
                # 去掉 markdown 代码块
                lines = answer.split("\n")
                json_lines = []
                in_json = False
                for line in lines:
                    if line.strip().startswith("```") and not in_json:
                        in_json = True
                        continue
                    elif line.strip().startswith("```") and in_json:
                        break
                    elif in_json:
                        json_lines.append(line)
                answer = "\n".join(json_lines)

            # 尝试找到 JSON 对象
            start = answer.find("{")
            end = answer.rfind("}") + 1
            if start >= 0 and end > start:
                answer = answer[start:end]

            try:
                result = json.loads(answer)
                if isinstance(result, dict) and "status" in result:
                    return result
            except json.JSONDecodeError:
                logger.warning("LLM 响应无法解析为 JSON: %s", answer[:200])

            return None

    except httpx.HTTPError as exc:
        logger.warning("LLM 调用失败: %s", exc)
        return None


def check_purpose_in_fol_scope(docs: DocBundle, rule_id: str, rule_name: str, dimension: str) -> RuleResult:
    """检查提款用途是否在 FOL 约定范围内（Row34）。

    输入：
    - DRAWDOWN_INSTRUCTION.purpose（提款用途）
    - FACILITY_LETTER.purpose 或 term_application.facts.purpose.clause_text（FOL 用途条款）

    输出：PASS/FAIL/WARN + 理由
    """
    drawdown_purpose = _get_first_field(docs, "DRAWDOWN_INSTRUCTION", "purpose")
    fol_purpose = _get_first_field(docs, "FACILITY_LETTER", "purpose")

    # 尝试从逐条款中提取 Purpose 条款
    if not fol_purpose:
        fol_docs = docs.by_type.get("FACILITY_LETTER") or []
        if fol_docs:
            facility_context = fol_docs[0].get("_facility_context") or {}
            term_app = facility_context.get("term_application") or {}
            facts = term_app.get("facts") or {}
            purpose_fact = facts.get("purpose") or {}
            if purpose_fact.get("status") == "accepted":
                fol_purpose = (purpose_fact.get("value") or {}).get("clause_text", "")

    if not drawdown_purpose:
        return RuleResult(rule_id, rule_name, dimension, Status.SKIP,
                         why="提款用途为空，无法校验是否在 FOL 范围内。")

    if not fol_purpose:
        return RuleResult(rule_id, rule_name, dimension, Status.WARN,
                         why="FOL 用途条款未识别，无法校验提款用途是否在约定范围内。",
                         suggestion="核实 FOL 中的资金用途范围条款。")

    system = """你是境外贷款单据审核助手。请判断提款用途是否在授信函（FOL）约定的用途范围内。

输出 JSON 格式：
{"status": "pass|fail|warn", "why": "判断理由（中文，50字以内）", "suggestion": "若不通过，给出建议（可选）"}

判断规则：
- pass：提款用途明确在 FOL 约定范围内（包括概括性包含关系，如 FOL 写"流动资金"，提款写"采购原材料"）
- fail：提款用途明确超出 FOL 约定范围
- warn：无法确定，需要人工核实

注意：
- 允许概括性包含关系
- 中英文差异不影响判断
- 如果 FOL 用途条款很宽泛（如"一般公司用途"），提款用途通常视为在范围内"""

    prompt = f"""请判断以下提款用途是否在 FOL 约定的用途范围内：

【提款用途】
{drawdown_purpose}

【FOL 用途条款】
{fol_purpose}

请输出 JSON 格式的判断结果。"""

    result = _call_llm(prompt, system)
    if not result:
        return RuleResult(rule_id, rule_name, dimension, Status.WARN,
                         why="语义检查服务暂不可用，无法判断提款用途是否在 FOL 范围内。",
                         suggestion="请人工核实提款用途是否在 FOL 约定范围内。")

    status_map = {"pass": Status.PASS, "fail": Status.FAIL, "warn": Status.WARN}
    status = status_map.get(result.get("status", "warn"), Status.WARN)
    why = result.get("why", "语义检查完成")
    suggestion = result.get("suggestion", "")

    return RuleResult(rule_id, rule_name, dimension, status, why=why, suggestion=suggestion)


def check_purpose_covers_goods(docs: DocBundle, rule_id: str, rule_name: str, dimension: str) -> RuleResult:
    """检查贷款用途与实际标的是否为包含关系（Row57）。

    输入：
    - DRAWDOWN_INSTRUCTION.purpose（提款用途）
    - 各支持性文件的 goods_or_service（标的）

    输出：PASS/FAIL/WARN + 理由
    """
    drawdown_purpose = _get_first_field(docs, "DRAWDOWN_INSTRUCTION", "purpose")
    goods_list = []
    for type_code in ["COMMERCIAL_CONTRACT", "COMMERCIAL_ORDER", "PROFORMA_INVOICE", "WAYBILL", "CUSTOMS_DECLARATION"]:
        goods_list.extend(_get_all_fields(docs, type_code, "goods_or_service"))

    if not drawdown_purpose:
        return RuleResult(rule_id, rule_name, dimension, Status.SKIP,
                         why="提款用途为空，无法校验与标的的包含关系。")

    if not goods_list:
        return RuleResult(rule_id, rule_name, dimension, Status.WARN,
                         why="支持性文件标的信息缺失，无法校验与提款用途的包含关系。")

    goods_text = "\n".join(f"- {g}" for g in goods_list[:10])  # 限制长度

    system = """你是境外贷款单据审核助手。请判断提款用途（概括性描述）是否涵盖实际采购标的（具体货物/服务）。

输出 JSON 格式：
{"status": "pass|fail|warn", "why": "判断理由（中文，50字以内）", "suggestion": "若不通过，给出建议（可选）"}

判断规则：
- pass：提款用途能够涵盖实际标的（如用途"采购钢材"，标的"热轧钢卷" → pass）
- fail：提款用途明显无法涵盖实际标的（如用途"办公用品采购"，标的"工业机床" → fail）
- warn：无法确定，需要人工核实

注意：
- 用途通常比标的更概括
- 允许合理的上下位关系
- 中英文差异不影响判断"""

    prompt = f"""请判断以下提款用途是否涵盖实际采购标的：

【提款用途】
{drawdown_purpose}

【各文件标的】
{goods_text}

请输出 JSON 格式的判断结果。"""

    result = _call_llm(prompt, system)
    if not result:
        return RuleResult(rule_id, rule_name, dimension, Status.WARN,
                         why="语义检查服务暂不可用，无法判断提款用途与标的的包含关系。",
                         suggestion="请人工核实提款用途是否涵盖实际标的。")

    status_map = {"pass": Status.PASS, "fail": Status.FAIL, "warn": Status.WARN}
    status = status_map.get(result.get("status", "warn"), Status.WARN)
    why = result.get("why", "语义检查完成")
    suggestion = result.get("suggestion", "")

    return RuleResult(rule_id, rule_name, dimension, status, why=why, suggestion=suggestion)


def check_goods_match_fol_purpose(docs: DocBundle, rule_id: str, rule_name: str, dimension: str) -> RuleResult:
    """检查标的是否符合 FOL 贷款用途（Row60）。

    输入：
    - FACILITY_LETTER.purpose（FOL 用途）
    - 各支持性文件的 goods_or_service（标的）

    输出：PASS/FAIL/WARN + 理由
    """
    fol_purpose = _get_first_field(docs, "FACILITY_LETTER", "purpose")
    goods_list = []
    for type_code in ["COMMERCIAL_CONTRACT", "COMMERCIAL_ORDER", "PROFORMA_INVOICE", "WAYBILL", "CUSTOMS_DECLARATION"]:
        goods_list.extend(_get_all_fields(docs, type_code, "goods_or_service"))

    if not fol_purpose:
        return RuleResult(rule_id, rule_name, dimension, Status.WARN,
                         why="FOL 用途条款未识别，无法校验标的是否符合贷款用途。")

    if not goods_list:
        return RuleResult(rule_id, rule_name, dimension, Status.SKIP,
                         why="支持性文件标的信息缺失，无法校验是否符合 FOL 用途。")

    goods_text = "\n".join(f"- {g}" for g in goods_list[:10])

    system = """你是境外贷款单据审核助手。请判断采购标的是否符合授信函（FOL）约定的贷款用途，是否可以使用贷款支付。

输出 JSON 格式：
{"status": "pass|fail|warn", "why": "判断理由（中文，50字以内）", "suggestion": "若不通过，给出建议（可选）"}

判断规则：
- pass：标的属于 FOL 约定用途可支付的范畴
- fail：标的明显不属于 FOL 约定用途可支付的范畴
- warn：无法确定，需要人工核实

注意：
- 考虑业务合理性
- 如果 FOL 用途很宽泛，标的通常视为符合"""

    prompt = f"""请判断以下采购标的是否符合 FOL 约定的贷款用途：

【FOL 用途条款】
{fol_purpose}

【各文件标的】
{goods_text}

请输出 JSON 格式的判断结果。"""

    result = _call_llm(prompt, system)
    if not result:
        return RuleResult(rule_id, rule_name, dimension, Status.WARN,
                         why="语义检查服务暂不可用，无法判断标的是否符合 FOL 用途。",
                         suggestion="请人工核实标的是否符合 FOL 贷款用途。")

    status_map = {"pass": Status.PASS, "fail": Status.FAIL, "warn": Status.WARN}
    status = status_map.get(result.get("status", "warn"), Status.WARN)
    why = result.get("why", "语义检查完成")
    suggestion = result.get("suggestion", "")

    return RuleResult(rule_id, rule_name, dimension, status, why=why, suggestion=suggestion)


def check_goods_regulatory_compliance(docs: DocBundle, rule_id: str, rule_name: str, dimension: str) -> RuleResult:
    """检查标的是否满足监管法规要求（Row59）。

    输入：
    - 各支持性文件的 goods_or_service（标的）

    输出：PASS/FAIL/WARN + 理由
    需要结合 RAG 检索法规库。
    """
    goods_list = []
    for type_code in ["COMMERCIAL_CONTRACT", "PROFORMA_INVOICE"]:
        goods_list.extend(_get_all_fields(docs, type_code, "goods_or_service"))

    if not goods_list:
        return RuleResult(rule_id, rule_name, dimension, Status.SKIP,
                         why="支持性文件标的信息缺失，无法校验监管法规符合性。")

    goods_text = "、".join(set(goods_list))

    # 尝试调用 RAG 检索法规
    rag_context = ""
    if settings.RAG_BASE_URL:
        try:
            from .rag_service import RAGClient
            rag = RAGClient()
            if rag.configured:
                result = rag.query(query=f"{goods_text} 进出口监管 许可 禁止", scope="knowledge_base", top_k=3)
                evidence = result.get("evidence", [])
                if evidence:
                    rag_context = "\n\n【知识库参考】\n" + "\n---\n".join(
                        f"{e.get('document_name', '知识库')}: {e.get('content', '')[:500]}"
                        for e in evidence[:3]
                    )
        except Exception as exc:
            logger.warning("RAG 检索失败: %s", exc)

    system = """你是境外贷款单据审核助手。请判断采购标的是否涉及进出口监管、许可或禁止领域。

输出 JSON 格式：
{"status": "pass|fail|warn", "why": "判断理由（中文，50字以内）", "suggestion": "若需要审批，给出建议"}

判断规则：
- pass：标的为普通商品/服务，无需特殊监管或许可
- fail：标的明确属于禁止进出口或限制领域
- warn：标的可能涉及监管/许可，需要进一步核实

常见需监管的标的：
- 军品、双用途物项
- 化学品、药品
- 农产品、食品
- 濒危物种及相关制品
- 文化遗产
- 贵金属、钻石

如果有知识库参考，请结合参考内容判断。"""

    prompt = f"""请判断以下采购标的是否涉及进出口监管、许可或禁止领域：

【采购标的】
{goods_text}
{rag_context}

请输出 JSON 格式的判断结果。"""

    result = _call_llm(prompt, system)
    if not result:
        return RuleResult(rule_id, rule_name, dimension, Status.WARN,
                         why="语义检查服务暂不可用，无法判断标的监管法规符合性。",
                         suggestion="请人工核实标的是否涉及监管/许可要求。")

    status_map = {"pass": Status.PASS, "fail": Status.FAIL, "warn": Status.WARN}
    status = status_map.get(result.get("status", "warn"), Status.WARN)
    why = result.get("why", "语义检查完成")
    suggestion = result.get("suggestion", "")

    return RuleResult(rule_id, rule_name, dimension, status, why=why, suggestion=suggestion)
