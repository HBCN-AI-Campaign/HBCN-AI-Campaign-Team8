"""LangGraph orchestrates domain adapters; it does not own task approval state."""
from __future__ import annotations

from typing import TypedDict
import asyncio
import hashlib
import json

from langgraph.graph import END, START, StateGraph

from .contracts import Finding, ReviewReport, Snapshot, summarize
from .decision import accept_decision, semantic_refs, supported_answer
from .decision_service import configured_decision
from .llm import SharedAIJudgment
from .rules import evaluate


class ReviewState(TypedDict):
    snapshot: Snapshot
    findings: list[Finding]
    trace: list[str]
    report: ReviewReport
    attempt: dict[str,str]


def preserve_resolved(findings, preserved):
    """Only server-owned, same-input conclusions may be retained on a retry."""
    resolved={f.id:f for f in (preserved or []) if f.status!="pending"}
    return [resolved[f.id].model_copy(deep=True) if f.id in resolved else f for f in findings]


def build_graph(*, decision=None, llm=None, preserved=None, checkpointer=None):
    decision = decision if decision is not None else configured_decision()
    llm = llm if llm is not None else SharedAIJudgment()

    def rules(state):
        snapshot=state["snapshot"]
        findings=preserve_resolved(evaluate(snapshot),preserved)
        # Expose the same complete supporting facts to models and human reviewers.
        for finding in findings:
            if finding.route!="semantic":continue
            refs=semantic_refs(snapshot,finding.rule_id)
            if refs:
                evidence={e.ref:e for e in finding.evidence}
                evidence.update({e.ref:e for d in snapshot.documents for e in d.sources.values() if e.ref in refs})
                finding.evidence=list(evidence.values())
        return {"findings":findings, "trace":["字段质量与强规则已运行"]}

    async def model(state):
        findings=[f.model_copy(deep=True) for f in state["findings"]]
        for f in findings:
            if f.status != "pending" or f.route != "semantic":continue
            if not semantic_refs(state["snapshot"],f.rule_id):
                f.notes.append("缺少本规则所需的完整已核对事实，模型不能代填")
                continue
            try:
                answer=await asyncio.wait_for(decision.judge(state["snapshot"],f),timeout=10)
                if answer and accept_decision(state["snapshot"],f,answer,decision.certificate):
                    f.original_status=f.status
                    f.status=answer.status
                    f.reason=answer.reason
                    f.lane="decision"
                    f.model_version=answer.model_version
                    f.model_release_sha256=decision.certificate.release_digest
                    f.probability=answer.probability
                    f.route="none"
                else:
                    f.notes.append(getattr(decision,"unavailable_reason","决策模型缺少合格校准/适用证据或置信度不足90%，升级语言模型"))
            except Exception:
                f.notes.append("决策模型调用或输出校验失败，升级语言模型")
        return {"findings":findings,"trace":state["trace"]+["决策模型门槛检查完成"]}

    async def language(state):
        findings=[f.model_copy(deep=True) for f in state["findings"]]
        calls=0
        for f in findings:
            if f.status != "pending" or f.route != "semantic":continue
            if not semantic_refs(state["snapshot"],f.rule_id):continue
            if calls>=3:
                f.notes.append("本轮语言模型最多处理3个语义项，其余待人工；未覆盖不等于通过")
                continue
            calls+=1
            try:
                answer=await asyncio.wait_for(llm.judge(state["snapshot"],f),timeout=45)
                if answer and supported_answer(state["snapshot"],f,answer.evidence_refs):
                    f.original_status=f.status
                    f.status=answer.status
                    f.reason=answer.reason
                    f.lane="llm"
                    f.model_version=answer.model_version
                    f.route="none" if answer.status!="pending" else "facts"
                else:
                    f.notes.append("语言模型未就绪或无有效证据，待人工处置")
            except Exception:
                f.notes.append("语言模型调用或结构输出校验失败，待人工处置")
        return {"findings":findings,"trace":state["trace"]+["语言模型研判或明确待人工"]}

    def final(state):
        trace=state["trace"]+["汇总完成；终审仍由审核人员执行"]
        return {"trace":trace,"report":summarize(state["snapshot"],state["findings"],trace)}

    graph=StateGraph(ReviewState)
    graph.add_node("strong_rules",rules)
    graph.add_node("decision_model",model)
    graph.add_node("language_model",language)
    graph.add_node("summary",final)
    graph.add_edge(START,"strong_rules")
    graph.add_conditional_edges("strong_rules",lambda s:"models" if any(f.status=="pending" and f.route=="semantic" for f in s["findings"]) else "final",
                                {"models":"decision_model","final":"summary"})
    graph.add_edge("decision_model","language_model")
    graph.add_edge("language_model","summary")
    graph.add_edge("summary",END)
    return graph.compile(checkpointer=checkpointer)


async def run_review(snapshot: Snapshot, *, checkpointer=None, thread_id=None, resume=False, **providers) -> ReviewReport:
    from .durability import RecoveryConflict, implementation_digest
    graph=build_graph(checkpointer=checkpointer,**providers)
    config={"recursion_limit":8}
    initial={"snapshot":snapshot}
    invoke_options={}
    if checkpointer is not None:
        if not thread_id:raise ValueError("A durable attempt needs a server-owned thread ID")
        config["configurable"]={"thread_id":thread_id}
        attempt={"input_digest":snapshot.digest,"implementation":implementation_digest(),
            "preserved_digest":hashlib.sha256(json.dumps(
                [f.model_dump(mode="json") for f in providers.get("preserved") or []],
                ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()}
        initial["attempt"]=attempt
        saved=await graph.aget_state(config)
        if saved.values:
            if not resume or saved.values.get("attempt")!=attempt:
                raise RecoveryConflict("检查点的材料、实现或上轮报告版本不匹配；请显式从头重审")
            saved_snapshot=Snapshot.model_validate(saved.values["snapshot"])
            if saved_snapshot.digest!=snapshot.digest:raise RecoveryConflict("检查点输入摘要不匹配")
            initial=None
        # Save each completed node before starting the next node.
        invoke_options["durability"]="sync"
    try:
        # Leave room for persistence within the API's 150-second deadline.
        result=await asyncio.wait_for(
            graph.ainvoke(initial,config,**invoke_options),timeout=140)
        return result["report"]
    except TimeoutError:
        # Preserve independently reproducible rule findings. A cancelled graph
        # cannot supply a complete set of model judgments, so do not accept any.
        findings=preserve_resolved(evaluate(snapshot),providers.get("preserved"))
        for finding in findings:
            if finding.status=="pending" and finding.route=="semantic":
                finding.notes.append("模型研判超过本轮总时限，保留强规则结果；本项仍待人工补充事实后重新审核")
        return summarize(snapshot,findings,["字段质量与强规则已运行","模型研判总时限已到，未接纳本轮模型结论"])
