import {expect, test} from 'bun:test'
import {readFileSync} from 'node:fs'
import {runInNewContext} from 'node:vm'
import {parseKnowledge} from './knowledge-mode'

const source = readFileSync(new URL('./index.ts', import.meta.url), 'utf8')
const transpiler = new Bun.Transpiler({loader:'ts'})
function fragment(start:string,end:string){
  const first=source.indexOf(start)
  return transpiler.transformSync(source.slice(first,source.indexOf(end,first)))
}

test('ordinary chat parses its per-run library and starts after existing references',()=>{
  const input={assistant_protocol:2,message:'追问',instructions:'',conversation:[],
    evidence:[{id:'field',text:'原有字段',reference_id:'E3'}],
    knowledge:{library:'shared',base_url:'http://shared.test',scope:'law',headers:{Authorization:'fixture'}}}
  const result=runInNewContext(fragment('function parseRun(','async function readLimitedBody(')+'\nparseRun(input)',{
    input,parseKnowledge,parseWorkspace:()=>undefined,ASSISTANT_PROTOCOL:2,MAX_CONVERSATION_ITEMS:12,
    MAX_CONVERSATION_TEXT:4000,MAX_EVIDENCE_ITEMS:20,MAX_EVIDENCE_TEXT:4000,APPROVED_MODELS:[]})
  expect(result.knowledge).toMatchObject({library:'shared',scope:'law'})
  expect(result.knowledge_state.referenceOffset).toBe(3)
})

test('ordinary chat passes the authorized connection and current evidence state to retrieval', async()=>{
  for(const library of ['personal','shared']){
    const config={library,base_url:`http://${library}.test`,scope:'law',headers:{Authorization:'fixture'}}
    const run={mode:'chat',source_policy:'auto',knowledge:config,knowledge_state:{evidence:[],referenceOffset:2}}
    const added:any[]=[],calls:any[]=[]
    const context={Plugin:{define:(x:any)=>x},activeRuns:new Map([['fixture',run]]),resolve:(x:any)=>x,
      BUSINESS_RESULT_TOOL:'submit_business_review_result',businessResultSchema:{},WORKSPACE_TOOL:'file_workspace',workspaceInput:{},EVIDENCE_TOOL:'read_authorized_evidence',RAG_TOOL:'rag_search',PUBLIC_FX_TOOL:'read_public_fx_reference',
      boundedInteger:()=>4, searchKnowledge:async(...args:any[])=>{calls.push(args);return{content:'fixture',metadata:{result_count:1}}}}
    const plugin=runInNewContext(fragment('function runtimePlugin(','function getHost()')+'\nruntimePlugin()',context)
    await plugin.setup({location:{directory:'fixture'},tool:{list:async()=>[],hook:async()=>({}),transform:async(fn:any)=>fn({add:(tool:any)=>added.push(tool)})}})
    await added.find(tool=>tool.name==='rag_search').execute({query:'追问'},{sessionID:'fixture',id:'call'})
    expect(calls).toEqual([[config,run.knowledge_state,'追问',4]])
  }
})
