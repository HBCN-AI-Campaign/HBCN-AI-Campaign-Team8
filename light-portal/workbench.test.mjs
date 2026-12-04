import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {taskRow,summaryText,visibleTasks,creationOptions} from './task-presentation.js';

test('real summaries remain separate from capped visible rows',()=>{
 assert.equal(summaryText({total_tasks:214,pending:12,ai_reviewing:3,to_recheck:4},'loan'),'当前可见 214 项 · 待处理 12 · 审核中 3 · 待复核 4');
 assert.equal(summaryText({counts:{accessibleCases:315,myCases:4,awaitingAssignment:2}},'guarantee'),'当前可见 315 项 · 我负责 4 项 · 待指派 2 项');
});
test('task row preserves number, business stage and native continuation path',()=>{
 const row=taskRow({id:'case-a',caseNumber:'CGT-12',title:'Case',status:'collecting_materials',stage:'awaiting_checker',preReviewStatus:'results_pending',roundNumber:2,outstandingCount:4},'guarantee');
 assert.equal(row.code,'CGT-12');assert.equal(row.status,'待独立复核');assert.equal(row.detail,'第 2 轮 · 剩余 4 项');assert.equal(row.href,'/guarantee/cases/case-a/reports');
 const loan=taskRow({task_code:'LOAN-1',borrower:'Customer',status:'to_recheck'},'loan');
 assert.equal(loan.code,'LOAN-1');assert.equal(loan.status,'待复核');assert.equal(loan.href,'/loan/tasks/LOAN-1');
 assert.equal(taskRow({id:'case-b',status:'unexpected'},'guarantee').status,'状态待查询');
});
test('business filtering keeps native statuses and only authorized creation targets',()=>{
 const sources={loan:[{task_code:'L1',status:'to_recheck'}],guarantee:[{id:'G1',stage:'awaiting_checker'}]};
 assert.equal(visibleTasks(sources,'all').length,2);
 assert.equal(visibleTasks(sources,'guarantee')[0].status,'待独立复核');
 assert.equal(visibleTasks(sources,'loan')[0].href,'/loan/tasks/L1');
 assert.deepEqual(creationOptions('reviewer',[]),[]);
 assert.deepEqual(creationOptions('operator',[]).map(x=>x.href),['/loan/create']);
 assert.deepEqual(creationOptions('reviewer',['case:create']).map(x=>x.href),['/guarantee/cases/new']);
});

test('failed refresh clears only failed business and leaves accessible tasks usable',async()=>{
 class Element {
  children=[];textContent='';hidden=false;value='';listeners={};
  replaceChildren(){this.children=[];this.textContent='';this.value='';}
  append(...items){this.children.push(...items);if(!this.value&&items[0]?.value)this.value=items[0].value;}
  addEventListener(name,fn){this.listeners[name]=fn;}
 }
 const nodes=new Map(),document={getElementById:id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);},querySelectorAll:()=>[],createElement:()=>new Element()};
 document.getElementById('business-filter').value='all';let failLoan=false;
 const context=vm.createContext({document,summaryText,visibleTasks,creationOptions,FormData:class{},location:{assign:()=>{}},fetch:async path=>{
  let data={};let ok=true;
  if(path==='/api/session')data={label:'Maker',loan:{role:'operator'}};
  else if(path==='/loan/api/tasks') {ok=!failLoan;data=[{task_code:'L1',status:'pending'}];}
  else if(path==='/loan/api/tasks/dashboard')data={total_tasks:100,pending:5,ai_reviewing:0,to_recheck:0};
  else if(path.endsWith('/auth/session'))data={authenticated:true,allowed_actions:[]};
  else if(path.endsWith('/workbench'))data={counts:{accessibleCases:1,myCases:1,awaitingAssignment:0},workItems:[]};
  else data={items:[{id:'G1',stage:'awaiting_checker'}]};
  return {ok,json:async()=>data};
 }});
 const code=readFileSync(new URL('./app.js',import.meta.url),'utf8').replace(/^import .*;\r?\n/,'').replace(/void refresh\(\);\s*$/,'');
 vm.runInContext(code+'\nthis.runRefresh=refresh;',context);await context.runRefresh();
 assert.equal(nodes.get('task-rows').children.length,2);
 failLoan=true;await context.runRefresh();
 assert.equal(nodes.get('task-rows').children.length,1);
 assert.match(nodes.get('loan-summary').textContent,/当前数据不可用/);
 assert.match(nodes.get('guarantee-summary').textContent,/当前可见 1 项/);
 nodes.get('business-filter').value='loan';nodes.get('business-filter').listeners.change();
 assert.equal(nodes.get('task-rows').children.length,0);assert.equal(nodes.get('task-empty').hidden,false);
 assert.equal(nodes.get('create-task').hidden,false);
 nodes.get('business-filter').value='guarantee';nodes.get('business-filter').listeners.change();
 assert.equal(nodes.get('task-rows').children.length,1);assert.equal(nodes.get('create-task').hidden,true);
});
