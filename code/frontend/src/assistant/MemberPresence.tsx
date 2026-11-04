import {useEffect,useRef,useState} from 'react'
import {Alert,App,Avatar,Button,List,Popover,Spin} from 'antd'
import {collaborationApi,type Member} from './collaboration'
import type {AssistantSession} from './types'
import {avatarFor} from './avatar'
import {accountDisplayName} from '@/accountLabels'

export function MemberPresence({session,revision,onChanged}:{session?:AssistantSession;revision:number;onChanged:()=>Promise<void>}){
 const {modal}=App.useApp()
 const [people,setPeople]=useState<Member[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(false),[busy,setBusy]=useState(false)
 const [open,setOpen]=useState(false)
 const id=session?.id
 const activeId=useRef(id)
 activeId.current=id
 useEffect(()=>{setOpen(false);setPeople([]);setError('');setBusy(false)},[id])
 useEffect(()=>{
   if(!id)return
   let current=true,inFlight=false
   const load=async()=>{
     if(inFlight)return
     inFlight=true;setLoading(true)
     try{const value=await collaborationApi.members(id);if(current){setPeople(value.map(person=>({...person,name:accountDisplayName(person.name)})));setError('')}}
     catch(e){if(current){setPeople([]);setError(e instanceof Error?e.message:'成员读取失败')}}
     finally{inFlight=false;if(current)setLoading(false)}
   }
   void load();const timer=setInterval(()=>{if(document.visibilityState!=='hidden')void load()},5000)
   return()=>{current=false;clearInterval(timer)}
 },[id,revision])
 if(!id)return null
 async function remove(person:Member){
   const sessionId=id!
   setBusy(true)
   try{await collaborationApi.revoke(sessionId,person.user_id);if(activeId.current!==sessionId)return;setPeople(items=>items.filter(p=>p.user_id!==person.user_id));await onChanged()}
   catch(e){if(activeId.current===sessionId)setError(e instanceof Error?e.message:'移除失败')}
   finally{if(activeId.current===sessionId)setBusy(false)}
 }
 return <Popover open={open} onOpenChange={setOpen} trigger="click" placement="bottomRight" content={<div className="hy-member-popover">
   <strong>会话成员{!error&&` · ${people.length}`}</strong>
   {error&&<Alert type="error" message={error}/>}
   <Spin spinning={loading}><List size="small" dataSource={people} renderItem={person=><List.Item actions={session?.can_manage&&person.role!=='owner'?[<Button type="text" size="small" key="remove" disabled={busy} onClick={()=>modal.confirm({title:`移出 ${person.name}？`,content:'对方将失去本会话访问权限。',okText:'移出',cancelText:'取消',onOk:()=>remove(person)})}>移出</Button>]:[]}>
     <List.Item.Meta avatar={<Avatar src={avatarFor(person.user_id)}/>} title={person.name+(person.is_self?'（你）':'')} description={person.role==='owner'?'创建人':person.active?'会话成员':'账号已停用'}/>
   </List.Item>}/></Spin>
 </div>}><button className="hy-member-trigger" aria-label={error?'会话成员读取失败':`会话成员，共 ${people.length} 人`}>
   <Avatar.Group size={24} max={{count:3}}>{people.map(person=><Avatar key={person.user_id} src={avatarFor(person.user_id)}>{person.name.slice(0,1)}</Avatar>)}</Avatar.Group><span>{error?'成员':loading&&!people.length?'…':`${people.length} 人`}</span>
 </button></Popover>
}
