import {summaryText,visibleTasks,creationOptions} from './task-presentation.js';
let refreshVersion=0;
let sources={loan:[],guarantee:[]},createOptions=[];
const node=id=>document.getElementById(id);
async function request(path, options={}) {
 const response=await fetch(path,{credentials:'same-origin',...options});
 const data=await response.json().catch(()=>({}));
 if(!response.ok)throw new Error(data.detail||'读取失败，请稍后重试。');
 return data;
}
function message(id,text){node(id).textContent=text;}
function render(){
 const business=node('business-filter').value||'all',rows=visibleTasks(sources,business),target=node('task-rows');target.replaceChildren();
 node('task-empty').hidden=rows.length>0;
 for(const view of rows){const row=document.createElement('tr');
  const type=document.createElement('td');type.textContent=view.business==='loan'?'贷款审核':'担保审核';
  const identity=document.createElement('td'),title=document.createElement('strong'),code=document.createElement('span');title.textContent=view.title;code.className='task-meta';code.textContent=[view.code,view.detail].filter(Boolean).join(' · ');identity.append(title,code);
  const state=document.createElement('td');state.textContent=view.status;
  const action=document.createElement('td'),link=document.createElement('a');link.href=view.href;link.textContent=view.action;action.append(link);row.append(type,identity,state,action);target.append(row);
 }
 const choices=createOptions.filter(item=>business==='all'||item.business===business),select=node('create-business');select.replaceChildren();
 for(const item of choices){const option=document.createElement('option');option.value=item.business;option.textContent=item.label;select.append(option);}
 select.hidden=business!=='all'||choices.length<2;node('create-task').hidden=choices.length===0;
}
async function refresh(){
 const version=++refreshVersion;createOptions=[];render();
 try {const session=await request('/api/session');if(version!==refreshVersion)return;
 node('login-panel').hidden=true;node('workspace').hidden=false;node('logout').hidden=false;message('identity',session.label);
 const results=await Promise.allSettled([Promise.all([request('/loan/api/tasks'),request('/loan/api/tasks/dashboard')]),Promise.all([request('/guarantee/api/cases'),request('/guarantee/api/workbench')]),request('/guarantee/api/auth/session')]);
 if(version!==refreshVersion)return;
 for(let i=0;i<2;i++){const business=i?'guarantee':'loan',result=results[i];if(result.status==='fulfilled'){const [list,summary]=result.value,items=Array.isArray(list)?list:list.items||[];
  const work=new Map((summary.workItems||[]).map(item=>[item.caseId,item]));
  sources[business]=items.map(item=>({...work.get(item.id),...item}));message(business+'-summary',(i?'担保：':'贷款：')+summaryText(summary,business));
 }else{sources[business]=[];message(business+'-summary',(i?'担保：':'贷款：')+'当前数据不可用，请刷新重试。');}}
 const guaranteeSession=results[2].status==='fulfilled'?results[2].value:null;
 createOptions=creationOptions(session.loan?.role,guaranteeSession?.authenticated?guaranteeSession.allowed_actions:[]);render();
 }catch{if(version!==refreshVersion)return;sources={loan:[],guarantee:[]};createOptions=[];render();node('login-panel').hidden=false;node('workspace').hidden=true;node('logout').hidden=true;message('identity','');}
}
async function login(payload){message('login-message','正在登录…');try{await request('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});node('login-form').reset();message('login-message','');await refresh();}catch(error){message('login-message',error.message);}}
node('login-form').addEventListener('submit',event=>{event.preventDefault();const form=new FormData(event.currentTarget);void login({username:form.get('username'),password:form.get('password')});});
document.querySelectorAll('[data-role]').forEach(button=>button.addEventListener('click',async()=>{
 try {
  const account=await request('/api/login/prefill',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({shortcut:button.dataset.role})});
  const form=node('login-form');form.elements.namedItem('username').value=account.username;form.elements.namedItem('password').value=account.password;
  void login({username:account.username,password:account.password});
 } catch(error){message('login-message',error.message);}
}));
node('logout').addEventListener('click',async()=>{await request('/api/logout',{method:'POST'});location.replace('/');});
node('refresh').addEventListener('click',()=>void refresh());
node('business-filter').addEventListener('change',render);
node('create-task').addEventListener('click',()=>{const business=node('business-filter').value,choices=createOptions.filter(item=>business==='all'||item.business===business),choice=choices.find(item=>item.business===node('create-business').value)||choices[0];if(choice)location.assign(choice.href);});
void refresh();
