import React, {useState} from 'react';
import {ThoughtChain, type ThoughtChainItemType} from '@ant-design/x';
import type {CaseAssistToolCall, CaseAssistTraceStep} from '@hsbc/contracts/case-assistant';

type Status = CaseAssistTraceStep['status'];
type Handoff = Extract<CaseAssistTraceStep, {kind: 'a2a'}>;

const agentSteps: Record<Exclude<CaseAssistTraceStep['step'], 'evidence'>, {title: string; detail: string}> = {
  accept: {title: '案件助手', detail: '受理提问，固定本案范围和当前文件'},
  privacy: {title: '隐私处理', detail: '替换敏感信息后才出站'},
  model: {title: '云端大模型', detail: '整理回答'},
};
const statusText: Record<Status, string> = {running: '进行中', completed: '已完成', failed: '未完成', skipped: '已跳过'};
/** Why a hand-off or tool call stopped, in the reviewer's terms. Unlisted codes fall back to a plain sentence. */
const failures: Record<string, string> = {
  scope_denied: '委派已失效或超出本轮范围', document_tools_denied: '文档工具拒绝了这次调用，委派已失效或超出本轮范围',
  stale_revision: '案件已有新的修改，请重新提问', evidence_scope_denied: '取证范围与本轮提问不符',
  evidence_deadline_exceeded: '取证超时', evidence_agent_unreachable: '文档证据 Agent 暂时无法连接', document_tools_unreachable: '文档工具暂时无法连接',
  evidence_task_exists: '本轮已发起过取证', tool_result_invalid: '工具返回的内容不符合格式', parse_not_available: '这份文件的解析结果不可用',
  index_not_ready: '这份文件的检索索引尚未就绪', capability_disabled: '文档工具未开启',
};
const failure = (code: string | null) => (code && failures[code]) ?? '调用未完成';
/** Long protocol ids read as their ends; the full id stays on hover for audit. */
export const shortId = (id: string) => id.length > 12 ? `${id.slice(0, 4)}…${id.slice(-4)}` : id;
const joined = (...parts: Array<string | null | false>) => parts.filter(Boolean).join(' · ');

function toolResult(call: CaseAssistToolCall) {
  if (call.status === 'failed') return failure(call.errorCode);
  return call.tool === 'search_evidence' ? `命中 ${call.resultCount} 处` : call.resultCount ? '已确认锚点' : '锚点未确认';
}

/** The document evidence agent's own branch: what it called through MCP and what it handed back. */
function HandoffBranch({step}: {step: Handoff}) {
  const pages = step.pageNumbers.length ? `（第 ${step.pageNumbers.join('、')} 页）` : '';
  return <div className="case-assistant-branch">
    <ol aria-label="文档证据 Agent 的工具调用">
      {step.tools.map((call, index) => <li key={index} className={call.status === 'failed' ? 'is-failed' : undefined}>
        <span className="case-assistant-protocol">MCP</span>
        <code>{call.tool}</code>
        <span className="case-assistant-branch-result">{toolResult(call)}</span>
      </li>)}
      {step.status === 'running' && !step.tools.length && <li className="is-waiting"><span className="case-assistant-protocol">MCP</span><span className="case-assistant-branch-result">等待文档证据 Agent 调用工具</span></li>}
    </ol>
    {step.status !== 'running' && <p className="case-assistant-branch-artifact">
      <span>产物</span>{step.references ? `${step.references} 处原文位置${pages}，只含页码和锚点` : step.status === 'completed' ? '没有找到对应的原文位置' : failure(step.errorCode)}
    </p>}
    {step.taskId && <dl className="case-assistant-branch-meta">
      <div><dt>任务</dt><dd title={step.taskId}>{shortId(step.taskId)}</dd></div>
      <div><dt>协议</dt><dd>A2A {step.protocolVersion} · {step.binding}{step.taskState ? ` · ${step.taskState}` : ''}</dd></div>
    </dl>}
  </div>;
}

function marker(step: CaseAssistTraceStep) {
  return <span aria-hidden="true" className={`case-assistant-marker is-${step.kind} is-${step.status}`}/>;
}

function item(step: CaseAssistTraceStep): ThoughtChainItemType {
  const status = step.status === 'failed' && step.kind === 'a2a' ? `${statusText.failed}：${failure(step.errorCode)}` : statusText[step.status];
  if (step.kind === 'a2a') return {
    key: step.step, icon: marker(step), collapsible: true,
    title: <span className="case-assistant-step-title">A2A 交接<span className="case-assistant-handoff">案件助手 → 文档证据 Agent</span></span>,
    description: joined('取证任务', status),
    content: <HandoffBranch step={step}/>,
  };
  const label = agentSteps[step.step];
  // The kit's status icons colour success green; the markers carry state with text beside them instead.
  return {key: step.step, icon: marker(step), title: <span className="case-assistant-step-title">{label.title}</span>,
    description: joined(label.detail, step.status !== 'completed' && status)};
}

/** Collaboration steps the server recorded for one message: ids, states and counts, never content. Durations stay in the record, not on screen. */
export function CollaborationTrace({trace, live, initiallyOpen}: {trace: CaseAssistTraceStep[]; live: boolean; initiallyOpen: boolean}) {
  const [open, setOpen] = useState(initiallyOpen);
  const summary = joined(`${trace.length} 步`, live && '进行中');
  const id = `trace-${trace[0]?.at ?? 'turn'}`;
  return <section className="case-assistant-trace" aria-label="协作过程">
    <button type="button" className="case-assistant-trace-toggle" aria-expanded={open || live} aria-controls={id} onClick={() => setOpen(value => !value)} disabled={live}>
      <span className="case-assistant-trace-title">协作过程</span>
      <span className="case-assistant-trace-summary">{summary}</span>
      {!live && <span className="case-assistant-trace-action">{open ? '收起' : '展开'}</span>}
    </button>
    {(open || live) && <div id={id} role={live ? 'status' : undefined}>
      <ThoughtChain items={trace.map(item)} defaultExpandedKeys={['evidence']} line="solid"
        classNames={{root: 'case-assistant-chain'}}
        styles={{item: {paddingBlock: 0}, itemHeader: {minHeight: 0}, itemContent: {marginBlock: 4}}}/>
    </div>}
  </section>;
}
