const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const { createRequire } = require('node:module')
const runtimeRequire = createRequire('E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/assistant-runtime/package.json')
const frontendRequire = createRequire('E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/frontend/package.json')
const ts = runtimeRequire('typescript')
function load(relative, req) {
  const file = path.join(__dirname, 'overlay', relative)
  const result = ts.transpileModule(fs.readFileSync(file, 'utf8'), {fileName:file,
    reportDiagnostics:true,compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,esModuleInterop:true}})
  assert.equal((result.diagnostics || []).filter(x=>x.category===ts.DiagnosticCategory.Error).length,0)
  const mod={exports:{}}
  new Function('require','module','exports',result.outputText)(req,mod,mod.exports)
  return mod.exports
}
async function main() {
  const workspace = load('code/assistant-runtime/src/file-workspace.ts', runtimeRequire)
  const response={workspace_evidence:[{reference_id:'W33'},{reference_id:'W33'},{reference_id:'E1'},{reference_id:'invented'}],data:[{text:'真实节选'}]}
  let sent
  global.fetch=async (url,options)=>{sent=JSON.parse(options.body);return {ok:true,json:async()=>response}}
  const result=await workspace.executeWorkspace({url:'http://isolated.invalid',token:'test',files:[]},{action:'read_business',section:'document_text',workspace_evidence:['W999']})
  assert.deepEqual(result.metadata.workspace_evidence,['W33'])
  assert.equal(JSON.parse(result.content).data[0].text,'真实节选')
  assert.deepEqual(workspace.workspaceReferenceIds({workspace_evidence:null}),[])
  assert.equal(sent.action,'read_business')
  global.fetch=async()=>({ok:false,status:403,json:async()=>({detail:'拒绝',workspace_evidence:[{reference_id:'W999'}]})})
  await assert.rejects(()=>workspace.executeWorkspace({url:'http://isolated.invalid',token:'test',files:[]},{}),/拒绝/)
  console.log('PASS runtime: receipts come from successful callback only; duplicates/invalid IDs filtered; failed read rejects')
  const {JSDOM}=frontendRequire('jsdom')
  const dom=new JSDOM('<!doctype html><body></body>')
  global.window=dom.window;global.document=dom.window.document;global.NodeFilter=dom.window.NodeFilter
  const markdown=load('code/frontend/src/assistant/markdown.ts',frontendRequire)
  const html=markdown.renderMarkdownWithEvidence('原件 [W33]；法规 [E2]；未知 [W99]；`[W33]`',[
    {reference_id:'W33',source:'真实原件节选',page:1},
    {reference_id:'E2',source:'公共资料'}],71)
  const element=document.createElement('div');element.innerHTML=html
  const links=[...element.querySelectorAll('a.hy-citation-link')]
  assert.deepEqual(links.map(a=>a.dataset.citationReference),['W33','E2'])
  assert.equal(links[0].getAttribute('href'),'#assistant-citation-71-W33')
  assert.equal(element.querySelector('code').textContent,'[W33]')
  assert.ok(element.textContent.includes('[W99]'))
  const view=fs.readFileSync(path.join(__dirname,'overlay/code/frontend/src/views/AssistantView.tsx'),'utf8')
  const checked=ts.transpileModule(view,{fileName:'AssistantView.tsx',reportDiagnostics:true,
    compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}})
  assert.equal((checked.diagnostics||[]).filter(x=>x.category===ts.DiagnosticCategory.Error).length,0)
  assert.equal((view.match(/\^\[EW\]\\d\+\$/g)||[]).length,3)
  assert.ok(view.includes('assistant-citation-${messageKey}-${citation.reference_id}'))
  console.log('PASS UI: W/E links resolve to matching cards; unknown refs and code literals are not linked')
}
main().catch(error=>{console.error(error);process.exitCode=1})
