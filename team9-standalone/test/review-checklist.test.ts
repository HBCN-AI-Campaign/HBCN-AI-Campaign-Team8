import {PERSONAL_RETIRED_INPUTS} from '../packages/contracts/src/personal-requirements.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import {createMixedGuaranteeManifest} from '../packages/contracts/src/mixed-guarantee.js';
import {buildChecklist,type ChecklistInputDocument} from '../packages/server/src/modules/review/checklist.js';
import type {ReviewState} from '../packages/contracts/src/review.js';
import type {DocumentFieldObservation} from '../packages/contracts/src/documents.js';

const manifest=createMixedGuaranteeManifest('checklist_unit');
const field=manifest.fields.find(f=>f.id==='pg_field_5')!;
const evidence=(anchorId:string)=>({documentVersionId:'doc',parseRevision:'parse',directoryRevision:1,anchorId});
const object=(id:string)=>({objectId:id,kind:'guarantee' as const,role:'personal_guarantee',label:'Alex Lin',version:1,validity:'current' as const,confirmedBy:'maker',caseRevision:1,relations:[],evidence:[evidence(id)]});
const state={caseId:'case',revision:1,objects:[object('A'),object('B')],facts:[],materials:[],factRecords:[]} as unknown as ReviewState;
const doc={id:'doc',filename:'people.pdf',parseRevision:'parse',directoryRevision:1,state:'ready',adopted:true,projectionCurrent:true,taxonomyIds:['pg_guarantee'],unclassified:false,sourceNodes:{},fields:[{id:'observation',documentVersionId:'doc',parseRevision:'parse',fieldId:field.id,status:'extracted',candidates:[{rawValue:'Alex A',anchorIds:['A']},{rawValue:'Alex B',anchorIds:['B']}]} as unknown as DocumentFieldObservation]} satisfies ChecklistInputDocument;
test('complete definitions survive missing files and missing objects without inventing facts',()=>{
  const rows=buildChecklist(manifest,{...state,objects:[]},[]);
  assert.equal(rows.length,manifest.fields.filter(f=>!PERSONAL_RETIRED_INPUTS.has(f.id)).length);
  assert.equal(buildChecklist(manifest,{...state,objects:[],readOnly:true},[]).length,manifest.fields.length,'historical configuration is preserved');assert(rows.every(r=>r.objectId===null&&r.fact===null&&r.candidates.length===0));
  assert(rows.some(r=>r.status==='missing_material'));assert(rows.some(r=>r.fieldId===field.id));
});
test('same-name personal candidates require exact assigned source, not document membership',()=>{
  const rows=buildChecklist(manifest,state,[doc]).filter(r=>r.fieldId===field.id);
  assert.equal(rows.length,2);assert.deepEqual(rows[0]!.candidates.map(c=>c.value),['Alex A']);assert.deepEqual(rows[1]!.candidates.map(c=>c.value),['Alex B']);
  assert(rows.every(r=>r.status==='pending_confirmation'&&r.fact===null));
  const unassigned=buildChecklist(manifest,{...state,objects:state.objects.map(o=>({...o,evidence:[]}))},[doc]).filter(r=>r.fieldId===field.id);
  assert(unassigned.every(r=>r.candidates.length===0));
});
test('unknown files, failed processing and explicit non-applicability remain different',()=>{
  const row=(d:ChecklistInputDocument)=>buildChecklist(manifest,state,[d]).find(r=>r.fieldId===field.id)!;
  assert.equal(row({...doc,parseRevision:null,taxonomyIds:[],unclassified:true,state:'queued'}).status,'unprocessed');
  assert.equal(row({...doc,state:'failed'}).status,'uncertain');
  assert.equal(row({...doc,adopted:false}).status,'pending_confirmation');
  const fact={factId:'fact',objectId:'A',fieldId:field.id,state:'not_applicable',validity:'current',normalization:{status:'not_needed'},evidence:[]} as any;
  assert.equal(buildChecklist(manifest,{...state,facts:[fact]},[]).find(r=>r.fieldId===field.id&&r.objectId==='A')!.status,'not_applicable');
});
test('a material assigned to one person does not imply a missing value for another person',()=>{
  const rows=buildChecklist(manifest,{...state,objects:[object('A'),{...object('B'),evidence:[]}]},[doc]).filter(r=>r.fieldId===field.id);
  assert.equal(rows.find(r=>r.objectId==='A')!.status,'pending_confirmation');
  assert.equal(rows.find(r=>r.objectId==='B')!.status,'missing_material');
  const ambiguous=buildChecklist(manifest,{...state,objects:state.objects.map(o=>({...o,evidence:[]}))},[doc]).find(r=>r.fieldId===field.id)!;
  assert.equal(ambiguous.status,'pending_confirmation');assert.equal(ambiguous.candidates.length,0);
});
test('multiple companies in one file also require distinct source assignment',()=>{
  const companyField='cgt_field_12',companies={...state,objects:state.objects.map(o=>({...o,role:'corporate_guarantee',label:'Synthetic company'}))};
  const rows=buildChecklist(manifest,companies,[{...doc,taxonomyIds:['cgt_guarantee'],fields:doc.fields.map(f=>({...f,fieldId:companyField}))}]).filter(r=>r.fieldId===companyField);
  assert.deepEqual(rows.map(r=>r.candidates.map(c=>c.value)),[['Alex A'],['Alex B']]);
});
test('unassigned file previews retain evidence without becoming attributable candidates or facts',()=>{
  const row=buildChecklist(manifest,{...state,objects:[]},[doc]).find(r=>r.fieldId===field.id)!;
  assert.deepEqual(row.unassignedCandidates?.map(c=>c.value),['Alex A','Alex B']);
  assert.deepEqual(row.unassignedCandidates?.[0]?.evidence,[evidence('A')]);
  assert.deepEqual(row.candidates,[]);assert.equal(row.fact,null);assert.equal(row.objectId,null);
  assert.equal(row.status,'pending_confirmation');
  for(const change of [{projectionCurrent:false},{state:'running'},{parseRevision:null},{directoryRevision:null}]){
    assert.deepEqual(buildChecklist(manifest,{...state,objects:[]},[{...doc,...change}]).find(r=>r.fieldId===field.id)!.unassignedCandidates,[]);
  }
  assert(buildChecklist(manifest,state,[doc]).filter(r=>r.fieldId===field.id).every(r=>!r.unassignedCandidates?.length));
});

test('partial documents retain readable candidates without implying complete extraction',()=>{
  const row=buildChecklist(manifest,{...state,objects:[]},[{...doc,state:'partial'}]).find(r=>r.fieldId===field.id)!;
  assert.equal(row.unassignedCandidates?.length,2);assert.equal(row.status,'pending_confirmation');assert.equal(row.fact,null);
});
