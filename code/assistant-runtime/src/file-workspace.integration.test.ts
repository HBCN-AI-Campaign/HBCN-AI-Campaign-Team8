import {expect,test} from 'bun:test'

function stream(delta: unknown, finish='stop') {
  const body={id:'test-workspace',object:'chat.completion.chunk',created:1,model:'test-model',choices:[{index:0,delta,finish_reason:finish}]}
  return new Response(`data: ${JSON.stringify(body)}\n\ndata: [DONE]\n\n`,{headers:{'Content-Type':'text/event-stream'}})
}

test('real SDK registers workspace tool and executes read then fill with isolated provider', async()=>{
  let output='',errors='',requests=0
  const actions: string[]=[]
  const callback=Bun.serve({hostname:'127.0.0.1',port:0,async fetch(request){
    expect(request.headers.get('authorization')).toBe('Bearer workspace-secret')
    const operation=await request.json() as {action:string};actions.push(operation.action)
    return Response.json(operation.action==='read_file'
      ? {sheets:[{name:'Sheet1'}],rows:[{row:1,cells:{A1:'借款人'}}]}
      : {file:{id:'actual-output',name:'成品.xlsx'},written_count:1,errors:[]})
  }})
  const model=Bun.serve({hostname:'127.0.0.1',port:0,async fetch(request){
    const body=await request.json() as {messages:Array<{role:string;content:string}>;tools:Array<{function:{name:string}}>}
    expect(JSON.stringify(body.messages)).not.toContain('workspace-secret')
    expect(body.tools.some(item=>item.function.name==='file_workspace')).toBe(true)
    expect(body.tools.some(item=>['bash','write','edit'].includes(item.function.name))).toBe(false)
    requests++
    if(requests<3)return stream({tool_calls:[{index:0,id:`file-call-${requests}`,type:'function',function:{name:'file_workspace',arguments:JSON.stringify(requests===1
      ? {action:'read_file',file_id:'template'}
      : {action:'fill_excel',file_id:'template',edits:[{sheet:'Sheet1',cell:'B1',value:'测试借款人',source:'用户指定夹具'}]})}}]},'tool_calls')
    expect(JSON.stringify(body.messages)).toContain('actual-output')
    return stream({content:'成品.xlsx 已生成，请从会话附件下载。'})
  }})
  const child=Bun.spawn([process.execPath,'run','src/index.ts'],{cwd:import.meta.dir.replace(/[\\/]src$/,''),env:{...Bun.env,
    AI_API_KEY:'isolated-test',AI_BASE_URL:`http://127.0.0.1:${model.port}/v1`,AI_MODEL:'deepseek-v4.1-flash',
    ASSISTANT_RUNTIME_TOKEN:'test-runtime',ASSISTANT_RUNTIME_PORT:'0',AI_REQUEST_TIMEOUT_MS:'20000',
    PKULAW_MCP_TOKEN:'',RAG_BASE_URL:'',RAG_SERVICE_TOKEN:'',NODE_PATH:'',
  },stdout:'pipe',stderr:'pipe'})
  const read=async(reader:ReadableStream<Uint8Array>,append:(text:string)=>void)=>{for await(const chunk of reader)append(new TextDecoder().decode(chunk))}
  const out=read(child.stdout,text=>{output+=text}),err=read(child.stderr,text=>{errors+=text})
  try{
    const started=Date.now()
    while(!output.match(/listening on [^:]+:(\d+)/)&&Date.now()-started<20000)await Bun.sleep(100)
    const port=output.match(/listening on [^:]+:(\d+)/)?.[1]
    expect(port,output+'\n'+errors).toBeDefined()
    const response=await fetch(`http://127.0.0.1:${port}/runs`,{method:'POST',headers:{Authorization:'Bearer test-runtime','Content-Type':'application/json'},body:JSON.stringify({
      assistant_protocol:2,message:'填写模板',instructions:'按用户需求填表。',conversation:[],evidence:[],
      workspace:{url:`http://127.0.0.1:${callback.port}/execute`,token:'workspace-secret',files:[{id:'template',name:'模板.xlsx',kind:'input',size:100}]},
    })})
    expect(response.status).toBe(200)
    const result=await response.text()
    expect(result).toContain('file_workspace')
    expect(result).toContain('成品.xlsx 已生成')
    expect(actions).toEqual(['read_file','fill_excel'])
    expect(requests).toBe(3)
  }finally{
    child.kill();await child.exited;await Promise.all([out,err]);await callback.stop(true);await model.stop(true)
  }
},60000)
