import {expect, test} from 'bun:test'
import {executeWorkspace, parseWorkspace, workspacePrompt} from './file-workspace'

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
