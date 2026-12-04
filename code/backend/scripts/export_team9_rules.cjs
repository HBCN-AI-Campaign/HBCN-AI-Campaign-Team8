/* Export business configuration only. Never execute project installs or services. */
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const repo = path.resolve(__dirname, '../../..');
const source = path.resolve(process.argv[2] || '');
const destination = path.resolve(process.argv[3] || path.join(__dirname, '../app/rule_management/data/team9.json'));
if (!fs.existsSync(path.join(source, 'packages/contracts/src/review-config.ts'))) throw Error('Team9 source path required');
const frontendModules = path.join(repo, 'code/frontend/node_modules');
const esbuild = require(path.join(frontendModules, 'esbuild'));
const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'team9-business-export-'));
const bundled = path.join(folder, 'configuration.cjs');
const contracts = path.join(source, 'packages/contracts/src').replaceAll('\\', '/');
esbuild.buildSync({stdin: {contents: `
import {createCorporateGuaranteeManifest} from '${contracts}/corporate-requirements.ts';
import {createPersonalGuaranteeManifest} from '${contracts}/personal-requirements.ts';
import {CORPORATE_RULE_ROWS} from '${contracts}/corporate-requirements-data.ts';
import {PERSONAL_RULE_ROWS} from '${contracts}/personal-requirements-data.ts';
module.exports={corporate:createCorporateGuaranteeManifest('team8_import_corporate', {corporateSectionVersion:'source-fields-v2',corporateExtractionVersion:'source-fields-v2',corporateGuaranteeVersion:'bank-amount-v1',corporateArticlesVersion:'articles-fields-v1',corporateRmVersion:'rm-source-v2'}), personal:createPersonalGuaranteeManifest('team8_import_personal'), originalRows:{corporate:CORPORATE_RULE_ROWS,personal:PERSONAL_RULE_ROWS}};
`, resolveDir: source, loader:'ts'}, bundle:true, platform:'node', format:'cjs', outfile:bundled, nodePaths:[frontendModules,path.join(repo,'code/assistant-runtime/node_modules')], logLevel:'warning'});
const original = require(bundled);
function comparisonMappings(filename,name) {
  const text=fs.readFileSync(path.join(source,'packages/server/src/modules/review',filename),'utf8');
  const start=text.indexOf('=[',text.indexOf(`const ${name}:`));
  if(start<0) throw Error('Missing fixed business comparison mapping');
  const end=text.indexOf('\n];',start);
  // Only the declared literal array is evaluated by the bundle compiler.
  const outfile=path.join(folder,filename+'.cjs');
  esbuild.buildSync({stdin:{contents:'module.exports='+text.slice(start+1,end+2),loader:'ts'},
    outfile,platform:'node',format:'cjs',logLevel:'warning'});
  return require(outfile);
}
const comparisonTables={corporate:comparisonMappings('corporate-bank-checks.ts','corporateBankMappings'),
  personal:comparisonMappings('personal-bank-checks.ts','mappings')};
// Test examples are source test data, never rule facts or expected product answers.
function strip(value) {
  if (Array.isArray(value)) return value.map(strip);
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value)
    .filter(([key]) => !['tests','signatureTests','expected'].includes(key)).map(([k,v])=>[k,strip(v)]));
  return value;
}
function exportSet(kind) {
  const manifest=strip(original[kind]);
  const systemFieldIds=new Set(['review_business_date']);
  const code=id=>id.toUpperCase();
  const document_types=manifest.taxonomy.map(t=>({code:code(t.id),label:t.label,
    fields:manifest.fields.filter(f=>f.taxonomyIds?.includes(t.id)&&!systemFieldIds.has(f.id)).map(f=>({key:f.id,label:f.label,
      data_type:f.valueMultiplicity==='entities'&&f.type==='text'?'list':f.type==='amount'?'money':f.type==='date'?'date':f.type==='currency'?'currency_code':'text',
      note:f.semanticDefinition+(f.valueMultiplicity==='entities'&&f.type==='text'?'\n返回字符串数组，逐项保留全部独立实体名称或原文值，不只取第一位，不把不同人合并；同一实体的中英文写法保留对应关系。':''),
      aliases:f.aliases,required:f.requiredValue,visual:false,source_definition:f}))}));
  const rules=manifest.rules.map((r,index)=>{
    const rowNumber=Number(r.id.match(/_bank_(\d+)$/)?.[1]);
    const mapping=comparisonTables[kind].find(x=>x[0]===rowNumber);
    const comparison=mapping?{row:mapping[0],primaryField:mapping[1],counterpartFields:mapping[2],method:mapping[3]}:null;
    const inputs=[...new Set([...r.inputs,...(r.applicability?[r.applicability.fieldId]:[]),...(mapping?[mapping[1],...mapping[2]]:[])])];
    const dependencies=inputs.flatMap(key=>document_types.filter(t=>t.fields.some(f=>f.key===key)).map(t=>({document_type:t.code,field_key:key})));
    const sources=manifest.sources.filter(s=>r.sourceIds.includes(s.id));
    return {rule_id:r.id,rule_no:index+1,sub_no:1,title:r.label,category:kind==='corporate'?'公司担保':'个人担保',
      description:r.description||r.label,ai_prompt:[r.description||r.label,
        '执行定义与适用条件：'+JSON.stringify({...r,comparison}),
        '按本条适用条件及当前担保人、材料角色核对真实原文。未提取不等于原文不存在；原文留空不等于识别失败。保留条件、例外、具体差异和缺证，不把测试样例作为事实。',
        '签署只核有无、信息及授权组合，不判断笔迹真伪。工作值、原件事实与人工确认分别说明。'].join('\n'),
      dependencies,importance:'medium',enabled:true,execution_kind:'declarative_then_sdk',
      source_rule:{...r,comparison},source_mapping:{status:'mapped',source_file:'team9/public-configuration',mapping_rows:sources,source_definition:{...r,comparison}}};
  });
  return {id:`guarantee_${kind}`,name:kind==='corporate'?'贷前文件审核—公司担保':'贷前文件审核—个人担保',business_stage:'pre_loan',enabled:true,
    definition:{format:'business-rule-set/1',document_types,rules,sources:manifest.sources,
      system_fields:manifest.fields.filter(f=>systemFieldIds.has(f.id)).map(f=>({key:f.id,label:f.label,data_type:f.type,source:'review_snapshot',source_definition:f})),
      materials:manifest.materials,subject_roles:[`${kind}_guarantee`],parameters:manifest.parameters,
      source_manifest:manifest,original_rule_rows:original.originalRows[kind],
      source:{repository:'https://github.com/espelansa/crossborder-finance-review-agent-public',commit:'ae5323e9bf92ddb7413139bf0b76918f9fff601b'}}};
}
const output={format:'team9-business-export/1',sets:[exportSet('corporate'),exportSet('personal')]};
fs.mkdirSync(path.dirname(destination),{recursive:true});
fs.writeFileSync(destination,JSON.stringify(output,null,2)+'\n');
console.log(JSON.stringify(output.sets.map(s=>({id:s.id,types:s.definition.document_types.length,fields:s.definition.document_types.reduce((n,t)=>n+t.fields.length,0),rules:s.definition.rules.length}))));
