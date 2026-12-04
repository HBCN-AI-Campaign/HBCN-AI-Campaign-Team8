import React,{useEffect,useReducer,useRef,useState} from 'react';
import {Alert,App,Button} from 'antd';
import {useQuery,useQueryClient} from '@tanstack/react-query';
import type {ChecklistRow,CrossFileCheck} from '@hsbc/contracts/review-checklist';
import type {ReviewState} from '@hsbc/contracts/review';
import type {AnalysisState} from '@hsbc/contracts/review-delivery';
import {api,ApiError,errorText,newKey} from '../../api.ts';
import {useAuth} from '../../auth.tsx';
import {blocksView} from '../../ui.tsx';
import {semanticTasks,nextSemanticAction} from './cross-file-semantic-queue.ts';
import {semanticTaskProgress} from './semantic-progress-model.ts';
import {SemanticProgressInToolbar} from './semantic-progress.tsx';
import {clearRerun,requestRerun,rerunStatus,rerunnable,useRerunQueue} from './semantic-rerun.ts';
import {occupiedSemanticSlots,plannedSemanticRuns,semanticSlots,settledLaunches,type SemanticLaunch,type SemanticRun} from './semantic-scheduler.ts';

/** Whether this reviewer may start AI checks on the current revision. Shares the scheduler's cached read. */
export function useSemanticAnalysisAccess(state:ReviewState,needed:boolean){
  const {session}=useAuth();
  const metadata=useQuery({queryKey:['review-analysis-state',session.user?.accountId,state.caseId,state.revision],enabled:!state.readOnly&&needed,
    queryFn:({signal})=>api<AnalysisState>(`/api/cases/${state.caseId}/review-delivery/analysis`,{signal}),retry:false});
  const enabled=!state.readOnly&&!blocksView(metadata)&&metadata.data?.caseId===state.caseId&&metadata.data.revision===state.revision&&metadata.data.modelEnabled&&metadata.data.allowedActions.includes('review:analyze');
  return {metadata,enabled};
}

/** An editable checklist schedules all eligible fields, as many jobs at a time as the server allows (up to three,
 * following the private model queue), then any results the reviewer asked to check again. GET remains read-only.
 * `rowsUpdatedAt` is when the rows were read, so an accepted job holds its slot until the checklist shows it. */
export function CorporateSemanticActions({rows,state,progressRows=rows,rowsUpdatedAt=0}:{rows:ChecklistRow[];state:ReviewState;progressRows?:ChecklistRow[];rowsUpdatedAt?:number}){
  const {session}=useAuth(),{modal}=App.useApp(),cache=useQueryClient(),attempted=useRef(new Set<string>());
  const posting=useRef(new Map<string,SemanticRun>()),launched=useRef(new Map<string,SemanticLaunch>()),[,settle]=useReducer((n:number)=>n+1,0);
  // A revision the server called stale pauses new starts until the page has read the current one; a full analysis
  // queue pauses them until the next checklist read.
  const staleAt=useRef<number|undefined>(undefined),queueFullAt=useRef<number|undefined>(undefined);
  const [failed,setFailed]=useState(false),[rerunErrors,setRerunErrors]=useState<Array<{label:string;error:unknown}>>([]);
  const base=`/api/cases/${state.caseId}/review-delivery/analysis`;
  // Automatic first runs cover this round's scoped rows; a re-check may target any field the reviewer can see.
  const tasks=semanticTasks(rows),allTasks=semanticTasks(progressRows);
  const eligible=tasks.map(t=>t.check),allChecks=allTasks.map(t=>t.check);
  const {metadata,enabled}=useSemanticAnalysisAccess(state,allTasks.length>0);
  const slots=semanticSlots(metadata.data?.concurrency);
  const queue=useRerunQueue(state.caseId,state.roundId);
  // Both keys carry the revision: a check whose request met a stale revision is asked for once more under the next one.
  const key=(check:CrossFileCheck)=>JSON.stringify([state.caseId,state.roundId,state.revision,check.id,check.sources,check.semantic?.jobId]);
  const rerunKey=(check:CrossFileCheck)=>`rerun:${queue.get(check.id)?.requestId}:${check.id}:${state.revision}`;
  const sending=(id:string)=>posting.current.get(id)?.action==='rerun'||launched.current.has(id)&&queue.has(id);
  const status=(check:CrossFileCheck)=>sending(check.id)&&queue.has(check.id)?'running':rerunStatus(queue,check);
  const refreshRevision=async(revision:number)=>{
    await cache.refetchQueries({queryKey:['case-review',session.user?.accountId,state.caseId]});
    const newer=cache.getQueriesData<ReviewState>({queryKey:['case-review',session.user?.accountId,state.caseId]}).some(([,data])=>data?.caseId===state.caseId&&data.revision>revision);
    // Without a newer revision the check cannot be asked for again: report it rather than wait silently.
    if(!newer&&staleAt.current===revision){staleAt.current=undefined;setFailed(true);}
  };
  const send=(run:SemanticRun)=>{
    const {task,action}=run,id=task.check.id,revision=state.revision;
    posting.current.set(id,run);
    const request=action==='retry'
      ?api<{id:string}>(`${base}/${task.check.semantic!.jobId}/retry`,{method:'POST',body:{expectedRevision:revision,idempotencyKey:newKey()}})
      :api<{id:string}>(`${base}/cross-file`,{method:'POST',body:{checkId:id,fieldId:task.fieldId,expectedRevision:revision,idempotencyKey:newKey(),...(action==='rerun'?{rerunOf:task.check.semantic!.jobId}:{})}});
    void request.then(result=>{
      launched.current.set(id,{jobId:result.id,at:Date.now()});
      void cache.invalidateQueries({queryKey:['review-checklist',session.user?.accountId,state.caseId]});
    },error=>{
      const code=error instanceof ApiError&&(error.status===409||error.status===429)?error.code:undefined;
      if(code==='stale_revision'){
        // The case moved on, for example after the subjects were confirmed. This check is neither done nor failed:
        // it is asked for once more after the page reads the current revision.
        if(staleAt.current===undefined){staleAt.current=revision;void refreshRevision(revision).catch(()=>{staleAt.current=undefined;setFailed(true);});}
        return;
      }
      if(code==='analysis_queue_full'){attempted.current.delete(action==='rerun'?rerunKey(task.check):key(task.check));queueFullAt.current=rowsUpdatedAt;return;}
      // A re-check that cannot start is reported on its own and keeps the earlier result; the other queued checks continue.
      if(action!=='rerun'){setFailed(true);return;}
      clearRerun(state.caseId,state.roundId,[id]);setRerunErrors(current=>[...current,{label:task.check.label,error}]);
    }).finally(()=>{posting.current.delete(id);settle();});
  };
  if(staleAt.current!==undefined&&staleAt.current!==state.revision)staleAt.current=undefined;
  if(queueFullAt.current!==undefined&&queueFullAt.current!==rowsUpdatedAt)queueFullAt.current=undefined;
  const occupied=occupiedSemanticSlots({checks:allChecks,posting:posting.current.keys(),launched:launched.current,rowsUpdatedAt});
  const reruns=allTasks.filter(({check})=>status(check)==='queued').map(({check})=>({check,fieldId:queue.get(check.id)!.fieldId}));
  const paused=staleAt.current!==undefined||queueFullAt.current!==undefined;
  const planned=enabled&&!paused?plannedSemanticRuns({tasks,reruns,occupied,slots,attempted:attempted.current,key,rerunKey}):[];
  const next=tasks.some(({check:c})=>nextSemanticAction(c)&&!attempted.current.has(key(c)));
  const rerunning=allTasks.some(({check:c})=>status(c)==='queued'||status(c)==='running');
  const busy=posting.current.size>0||eligible.some(c=>c.semantic?.state==='pending');
  const rerunBusy=posting.current.size>0||allTasks.some(t=>t.check.semantic?.state==='pending');
  useEffect(()=>{
    for(const id of settledLaunches(allChecks,launched.current,rowsUpdatedAt))launched.current.delete(id);
    // Forget finished requests, requests that could not start, and checks that left this round. While a stale
    // revision is being re-read, a queued request is kept so it can be sent again under the new revision.
    if(queue.size){
      const settled=[...queue.keys()].filter(id=>{if(sending(id))return false;const task=allTasks.find(t=>t.check.id===id);
        return !task||status(task.check)==='done'||staleAt.current===undefined&&status(task.check)==='queued'&&attempted.current.has(rerunKey(task.check));});
      if(settled.length){clearRerun(state.caseId,state.roundId,settled);return;}
    }
    let sent=0;
    for(const run of planned){
      const runKey=run.action==='rerun'?rerunKey(run.task.check):key(run.task.check);
      if(attempted.current.has(runKey)||posting.current.has(run.task.check.id))continue;
      attempted.current.add(runKey);send(run);sent++;
    }
    if(sent)settle();
  });
  const retry=()=>{attempted.current.clear();staleAt.current=undefined;queueFullAt.current=undefined;setFailed(false);void metadata.refetch();void cache.invalidateQueries({queryKey:['review-checklist',session.user?.accountId,state.caseId]});};
  const candidates=allTasks.filter(t=>rerunnable(t.check));
  const recheck=()=>modal.confirm({title:'重新核对本轮自动核对？',okText:'重新核对',cancelText:'取消',width:480,
    content:`将按当前材料逐项重新执行 ${candidates.length} 个 AI 核对任务。每项开始后显示为核对中，完成后显示新结果；已保存的人工核对记录不变。`,
    onOk:()=>{setRerunErrors([]);requestRerun(state.caseId,state.roundId,candidates);}});
  const queued=[...queue.keys()].filter(id=>{const task=allTasks.find(t=>t.check.id===id);return !!task&&status(task.check)==='queued';});
  const action=state.readOnly||!enabled?null:rerunning
    ?<Button type="link" size="small" className="round-semantic-progress-action" disabled={!queued.length} onClick={()=>clearRerun(state.caseId,state.roundId,queued)}>停止重新核对</Button>
    :candidates.length?<Button type="link" size="small" className="round-semantic-progress-action" disabled={rerunBusy||!!next} onClick={recheck}>重新核对</Button>:null;
  return <>
    {!state.readOnly&&<SemanticProgressInToolbar progress={semanticTaskProgress(progressRows,tasks,queue)} active={busy||!!(enabled&&next)} rerunning={rerunning} action={action} blocked={metadata.isError||failed||!!(metadata.data&&!enabled)}/>}
    {metadata.isError||failed?<Alert type="error" title="部分自动核对未能启动" description="已完成的结果保留。请重试未启动的核对；系统错误不计为人工待办。" action={<Button size="small" onClick={retry}>重试核对</Button>}/>:
      eligible.length&&!state.readOnly&&metadata.data&&!enabled?<Alert type="warning" title="自动语义核对暂不可用" description={metadata.data.modelEnabled?'当前账号无权启动语义核对。':'语义核对服务尚未启用。'}/>:null}
    {!!rerunErrors.length&&<Alert type="warning" showIcon closable={{onClose:()=>setRerunErrors([]),'aria-label':'关闭重新核对提示'}} title={`${rerunErrors.length} 项未能重新核对，原结果保留`}
      description={<ul className="semantic-rerun-errors">{rerunErrors.map(({label,error},index)=><li key={index}>{label}：{errorText(error)}</li>)}</ul>}/>}
  </>;
}
