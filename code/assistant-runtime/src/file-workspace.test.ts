import {expect, test} from 'bun:test'
import {executeWorkspace, parseWorkspace, workspaceInput, workspacePrompt} from './file-workspace'

test('workspace tool keeps credentials out of the model prompt and propagates real failures', async()=>{
  const calls: unknown[] = []
  const server=Bun.serve({hostname:'127.0.0.1',port:0,async fetch(request){
    expect(request.headers.get('authorization')).toBe('Bearer scoped-secret')
    const body=await request.json() as {action:string};calls.push(body)
    return body.action==='fill_excel'
      ? Response.json({file:{id:'real-output',name:'成品.xlsx'},written_count:3,errors:[]})
      : Response.json({detail:'原件不可用'},{status:404})
  }})
  try{
    const workspace=parseWorkspace({url:`http://127.0.0.1:${server.port}/execute`,token:'scoped-secret',files:[{id:'template',name:'模板.xlsx',kind:'input',size:100}]})!
    expect(workspacePrompt(workspace)).toContain('模板.xlsx')
    expect(workspacePrompt(workspace)).not.toContain('scoped-secret')
    expect(workspacePrompt(workspace)).not.toContain('/execute')
    const result=await executeWorkspace(workspace,{action:'fill_excel'})
    expect(JSON.parse(result.content).file.id).toBe('real-output')
    expect(result.metadata.written_count).toBe(3)
    await expect(executeWorkspace(workspace,{action:'read_file'})).rejects.toThrow('原件不可用')
    expect(calls).toHaveLength(2)
    expect(()=>parseWorkspace({url:'file:///secret',token:'x',files:[]})).toThrow()
  }finally{await server.stop(true)}
})

test('linked tasks without office attachments can traverse all evidence pages and long historical records', async()=>{
  const calls: Array<Record<string, unknown>>=[]
  const server=Bun.serve({hostname:'127.0.0.1',port:0,async fetch(request){
    expect(request.headers.get('authorization')).toBe('Bearer task-scoped-secret')
    const operation=await request.json() as Record<string, unknown>;calls.push(operation)
    if(operation.section==='directory') return Response.json({task_code:'TASK-LOCAL',section:'directory',
      data:{results:23,review_runs:11,review_events:31}})
    if(operation.field_key==='*') return Response.json({section:'results',run_id:7,is_current:false,
      text:operation.offset===0?'first fragment':'last fragment',next_offset:operation.offset===0?4000:null})
    const start=Number(operation.start||0)
    return Response.json({section:'results',total:23,data:Array.from({length:Math.min(10,23-start)},(_,i)=>({finding_id:`F${start+i}`})),
      next_start:start+10<23?start+10:null})
  }})
  try{
    const workspace=parseWorkspace({url:`http://127.0.0.1:${server.port}/execute`,token:'task-scoped-secret',files:[],task_code:'TASK-LOCAL'})!
    const prompt=workspacePrompt(workspace)
    expect(prompt).toContain('没有附件也能读取')
    expect(prompt).toContain('review_runs')
    expect(prompt).toContain('next_offset')
    expect(prompt).not.toContain('task-scoped-secret')
    expect(workspaceInput.properties.section.enum).toContain('document_text')
    expect(workspaceInput.properties.section.enum).toContain('review_events')
    await executeWorkspace(workspace,{action:'read_business',section:'directory'})
    const found:string[]=[]
    let start:number|null=0
    while(start!==null){
      const result=JSON.parse((await executeWorkspace(workspace,{action:'read_business',section:'results',start})).content)
      found.push(...result.data.map((item:{finding_id:string})=>item.finding_id));start=result.next_start
    }
    expect(found).toHaveLength(23)
    expect(found.at(-1)).toBe('F22')
    const first=JSON.parse((await executeWorkspace(workspace,{action:'read_business',section:'results',run_id:7,start:2,field_key:'*',offset:0})).content)
    const last=JSON.parse((await executeWorkspace(workspace,{action:'read_business',section:'results',run_id:7,start:2,field_key:'*',offset:first.next_offset})).content)
    expect(last.is_current).toBe(false)
    expect(last.next_offset).toBeNull()
    expect(first.text+last.text).toBe('first fragmentlast fragment')
    expect(calls.at(-1)).toMatchObject({run_id:7,start:2,offset:4000})
  }finally{await server.stop(true)}
})
