import { describe,expect,it } from 'vitest'
import { projectTeam9Report,reportStatus } from '@/views/task-object/team9ReportProjection'
import type { BusinessReviewFinding,BusinessReviewRun,DocumentOut } from '@/types'
const f=(id:string,status:string,doc:number,extra:object={})=>({finding_id:id,rule_id:'r',rule_name:id,tier:'business',dimension:'A',status,document_ids:[doc],evidence:[],...extra}) as BusinessReviewFinding
const docs=[{id:1,type_code:'G',doc_code:'G-1'},{id:2,type_code:'G',doc_code:'G-2'}] as DocumentOut[]
describe('report projection',()=>{
 it('classifies all stored findings without risk or resolution changing results',()=>{
  const review={run_id:3,findings:[f('a','fail',1,{resolution:{action:'acknowledge'}}),f('b','needs_review',2),f('c','pass',1),f('d','not_applicable',1),f('e','pass',1,{pending_review:true}),f('f','pass',1,{c1_review:{service_error:'failed'}})]} as BusinessReviewRun
  const x=projectTeam9Report(review,docs,()=> '保证书');expect(x.groups[0].rows).toHaveLength(6);expect(x.groups[0].documentIds).toEqual([]);expect(x.counts).toEqual({issue:1,pending:1,incomplete:2,complete:2})
 })
 it('treats disabled and pending rules as incomplete',()=>{expect(reportStatus(f('x','pass',1,{current_rule_configuration:{enabled:false}}))).toBe('incomplete');expect(reportStatus(f('y','pass',1,{current_rule_configuration:{pending_review:true}}))).toBe('incomplete')})
 it('marks all findings incomplete when the review is stale',()=>{const review={run_id:3,is_current:false,findings:[f('x','pass',1),f('y','fail',1)]} as BusinessReviewRun;const result=projectTeam9Report(review,docs,x=>x);expect(result.counts).toEqual({issue:0,pending:0,incomplete:2,complete:0});expect(result.note).toContain('已过期')})
 it('does not infer rule target from evidence or subject scope',()=>{const review={run_id:3,findings:[f('x','fail',1,{subject_scope:{document_ids:[1]},evidence:[{doc_id:1}]})]} as BusinessReviewRun;expect(projectTeam9Report(review,docs,x=>x).groups[0].key).toBe('unassigned')})
 it('blocked pass cannot appear complete and fail retains issue',()=>{expect(reportStatus(f('x','pass',1,{completion_blocked_reason:'missing'}))).toBe('incomplete');expect(reportStatus(f('y','not_applicable',1,{resolution_review_required:true}))).toBe('incomplete');expect(reportStatus(f('z','fail',1,{hard_rule_difference:true}))).toBe('issue')})
 it('does not infer an absent document',()=>{const review={run_id:3,findings:[f('x','fail',999)]} as BusinessReviewRun;expect(projectTeam9Report(review,docs,x=>x).groups[0].key).toBe('unassigned')})
 it('uses only matching frozen rule-set, rule, version and hash for a declared target',()=>{
  const revision={rule_id:'pg_bank_4',rule_set_id:'guarantee_personal',version:1,content_hash:'4000e1fab1372aaa259e89cd71588b57a50eae0802d6e66513fcac4804a4564b',source_rule:{applicability:{fieldId:'material:pg_guarantee',equals:true}}}
  const review={run_id:5,findings:[f('a','fail',1,{rule_id:'pg_bank_4',rule_revision:revision,subject_id:'first',evidence:[{doc_id:2}]}),f('b','pass',2,{rule_id:'pg_bank_4',rule_revision:revision,subject_id:'second'}),f('c','pass',1,{rule_id:'pg_bank_4',rule_revision:{...revision,content_hash:'different'}}),f('d','pass',1,{rule_id:'pg_bank_4',rule_revision:{...revision,version:2}})]} as BusinessReviewRun
  const groups=projectTeam9Report(review,docs,x=>x).groups
  expect(groups.find(g=>g.key==='material:pg_guarantee')?.label).toBe('个人保证书')
  expect(groups.find(g=>g.key==='material:pg_guarantee')?.rows.map(r=>r.finding.finding_id)).toEqual(['a','b'])
  expect(groups.find(g=>g.key==='unassigned')?.rows.map(r=>r.finding.finding_id)).toEqual(['c','d'])
 })
})
