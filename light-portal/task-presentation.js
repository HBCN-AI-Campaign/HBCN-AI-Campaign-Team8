const loanStatuses={pending:'待处理',need_supplement:'待处理',ai_reviewing:'审核中',to_recheck:'待复核',completed:'已完成'};
// Same business wording as the native case status projection; unknowns stay explicit.
const guaranteeStatuses={assignment_required:'待指派',preparing:'准备材料',reviewing:'预审中',execution_failed:'预审失败',results_pending:'结果待处理',round_completed:'本轮预审完成',canceled:'预审已取消',stale:'结果待更新',closed:'案件已完结',collecting_materials:'材料整理中',result_to_confirm:'初审结果待确认',to_submit:'待提交复核',awaiting_checker:'待独立复核',returned:'已退回待修改',correcting:'复核更正中',round_confirmed:'本轮已复核'};
export function taskRow(item,business){
 if(business==='loan')return {code:item.task_code||'编号未提供',title:item.borrower||item.task_code||'贷款任务',status:loanStatuses[item.status]||'状态待查询',detail:'',href:'/loan/tasks/'+encodeURIComponent(item.task_code),action:'继续办理'};
 const state=item.lifecycle==='closed'||item.closure?'closed':item.stage||item.preReviewStatus||item.status;
 const review=['results_pending','round_completed','execution_failed','canceled','stale','reviewing','closed'].includes(item.preReviewStatus||state);
 return {code:item.caseNumber||item.reference||'编号未提供',title:item.title||item.caseNumber||'担保任务',status:guaranteeStatuses[state]||'状态待查询',
  detail:[item.roundNumber?`第 ${item.roundNumber} 轮`:null,typeof item.outstandingCount==='number'?`剩余 ${item.outstandingCount} 项`:null].filter(Boolean).join(' · '),
  href:'/guarantee/cases/'+encodeURIComponent(item.id||item.caseId)+'/'+(review?'reports':'materials'),action:review?'查看预审':'继续办理'};
}
export function summaryText(data,business){
 if(business==='loan')return `当前可见 ${data.total_tasks} 项 · 待处理 ${data.pending} · 审核中 ${data.ai_reviewing} · 待复核 ${data.to_recheck}`;
 const counts=data.counts;
 return `当前可见 ${counts.accessibleCases} 项 · 我负责 ${counts.myCases} 项 · 待指派 ${counts.awaitingAssignment} 项`;
}

export function visibleTasks(sources,business){
 return ['loan','guarantee'].filter(key=>business==='all'||key===business).flatMap(key=>(sources[key]||[]).map(item=>({...taskRow(item,key),business:key})));
}
export function creationOptions(loanRole,guaranteeActions){
 const options=[];
 if(loanRole==='operator')options.push({business:'loan',label:'贷款审核',href:'/loan/create'});
 if(Array.isArray(guaranteeActions)&&guaranteeActions.includes('case:create'))options.push({business:'guarantee',label:'担保审核',href:'/guarantee/cases/new'});
 return options;
}
