import type {DocumentBundle,DocumentFieldObservation,DocumentPageArtifact} from '@hsbc/contracts/documents';
import type {DocumentRegion,EvidenceAnchor} from '@hsbc/contracts/evidence';
import type {ReviewFieldDefinition} from '@hsbc/contracts/review-config';
import {anchorsForText,sha256,validateAnchorSource} from '../../document/evidence.js';
import {directorFormLines,type FormLine} from './director-notice-source.js';
import {textFieldRoleEvidence} from './field-role-evidence.js';
import {normalizeDocumentV2Value} from './field-values.js';
import {fieldDisplayText as display} from '@hsbc/contracts/document-presentation';

type Candidate=DocumentFieldObservation['candidates'][number];
type Input={fields:DocumentFieldObservation[];definitions:ReviewFieldDefinition[];pages:DocumentPageArtifact[];
  logicalDocuments:DocumentBundle['logicalDocuments'];anchors:EvidenceAnchor[]};
const version='rm-source-fields-v2';
const clauseVersion='rm-clause-layers-v1';
const ocrRank:Partial<Record<DocumentRegion['source'],number>>={vl_ocr:2,pp_ocr:1};
const clauseFold=(text:string)=>text.normalize('NFKC').toLowerCase().replace(/[\s\p{P}]/gu,'');
type Box=FormLine['box'];
/** Share of `inner` that lies within `outer`. */
const within=(inner:Box,outer:Box)=>{
  const w=Math.min(inner.x+inner.width,outer.x+outer.width)-Math.max(inner.x,outer.x),h=Math.min(inner.y+inner.height,outer.y+outer.height)-Math.max(inner.y,outer.y);
  return w>0&&h>0?w*h/(inner.width*inner.height):0;
};
/** Reading order of a single-column clause list: rows by vertical overlap, then left to right. */
function readingRows<T extends {line:FormLine}>(items:T[]):T[][] {
  const rows:T[][]=[];
  for(const item of [...items].sort((a,b)=>a.line.box.y-b.line.box.y||a.line.box.x-b.line.box.x)){
    const b=item.line.box,row=rows.find(r=>{const a=r[0]!.line.box;return Math.min(a.y+a.height,b.y+b.height)-Math.max(a.y,b.y)>=.5*Math.min(a.height,b.height);});
    if(row)row.push(item);else rows.push([item]);
  }
  return rows.map(row=>row.sort((a,b)=>a.line.box.x-b.line.box.x));
}
const rowText=(texts:string[])=>texts.reduce((text,next)=>!text?next:/^[;:,.)\]，。；：、）]/u.test(next)?text+next:`${text} ${next}`,'');
type Segment=NonNullable<Candidate['evidenceSegments']>[number];
type ClausePage={lines:Map<string,FormLine>;conflicted:Set<string>};
/** A clause quote can cover the same printed lines several times, because a VL
 * OCR paragraph, line OCR and native font runs are adjacent source units. Only
 * a quote made of whole anchored regions is rebuilt, and a copy is dropped only
 * where another layer at the same place reads the same words; any disagreement
 * keeps both, so the clause comparison still reports it. */
function dedupeClauseSegment(segment:Segment,page:ClausePage,byAnchor:Map<string,EvidenceAnchor>):Segment|null {
  const parts=segment.anchorIds.map(id=>{const anchor=byAnchor.get(id),line=anchor?.block_ids.length===1?page.lines.get(anchor.block_ids[0]!):undefined;return line?{id,line}:null;});
  if(!parts.length||parts.some(p=>!p))return null;
  const regions=[...new Map(parts.map(p=>[p!.line.region.region_id,{line:p!.line,ids:parts.filter(q=>q!.line===p!.line).map(q=>q!.id)}])).values()];
  let rest=segment.rawValue;
  for(const r of [...regions].sort((a,b)=>b.line.text.length-a.line.text.length)){const at=rest.indexOf(r.line.text);if(at<0)return null;rest=rest.slice(0,at)+'\n'+rest.slice(at+r.line.text.length);}
  if(rest.trim())return null;
  type Region=typeof regions[number];
  const natives=regions.filter(r=>r.line.region.source==='native_pdf'),ocr=regions.filter(r=>ocrRank[r.line.region.source]);
  const dropped=new Set<Region>(),corroborated=new Set<Region>();
  // Validated native runs are the file's own characters. An OCR copy gives way
  // only where the native runs inside it read the same words in page order.
  for(const o of ocr){
    const inside=natives.filter(n=>within(n.line.box,o.line.box)>=.8);
    if(inside.length&&clauseFold(readingRows(inside).flat().map(n=>n.line.text).join(''))===clauseFold(o.line.text)){dropped.add(o);inside.forEach(n=>corroborated.add(n));}
  }
  // Without native runs, a lower-ranked or shorter OCR copy gives way to one that contains it at the same place.
  const rank=(r:Region)=>ocrRank[r.line.region.source]!,size=(r:Region)=>clauseFold(r.line.text).length;
  for(const o of ocr)if(!dropped.has(o)&&ocr.some(p=>p!==o&&!dropped.has(p)&&(rank(p)>rank(o)||rank(p)===rank(o)&&size(p)>size(o))&&
    within(o.line.box,p.line.box)>=.8&&clauseFold(p.line.text).includes(clauseFold(o.line.text))))dropped.add(o);
  if(!dropped.size)return null;
  const kept=regions.filter(r=>!dropped.has(r));
  // Layers that disagree at one place stand only where another layer reads the same words.
  if(kept.some(r=>page.conflicted.has(r.line.region.region_id)&&!corroborated.has(r)))return null;
  const rows=readingRows(kept),rawValue=rows.map(row=>rowText(row.map(r=>r.line.text))).join('\n'),ids=unique(rows.flat().flatMap(r=>r.ids));
  return {rawValue,contextText:rawValue,anchorIds:ids,contextAnchorIds:ids,pageNumbers:segment.pageNumbers};
}
function dedupeClauseField(field:DocumentFieldObservation,pages:Map<number,ClausePage>,byAnchor:Map<string,EvidenceAnchor>,definition:ReviewFieldDefinition|undefined):DocumentFieldObservation {
  const rebuilt=field.candidates.map((c):Candidate|null=>{
    const segments:Segment[]=c.evidenceSegments?.length?c.evidenceSegments:
      [{rawValue:c.rawValue,contextText:c.contextText??c.rawValue,anchorIds:c.anchorIds,contextAnchorIds:c.contextAnchorIds??[],pageNumbers:c.pageNumbers}];
    const next=segments.map(s=>{const page=s.pageNumbers.length===1?pages.get(s.pageNumbers[0]!):undefined;return page?dedupeClauseSegment(s,page,byAnchor):null;});
    if(next.every(s=>!s))return null;
    const out=segments.map((s,i)=>next[i]??s);
    return {...c,rawValue:out[0]!.rawValue,normalizedValue:out.length===1&&definition?normalizeDocumentV2Value(out[0]!.rawValue,definition.type,definition.valueKind):null,
      displayValue:out.map(s=>display(s.rawValue)).join(' … '),evidenceSegments:out,contextText:out[0]!.contextText,
      anchorIds:unique(out.flatMap(s=>s.anchorIds)),contextAnchorIds:unique(out.flatMap(s=>s.contextAnchorIds))};
  });
  if(rebuilt.every(c=>!c))return field;
  const candidates=field.candidates.map((c,i)=>rebuilt[i]??c);
  const prior=field.semanticFilter?.originalCandidates??field.candidates.map((c,i)=>({...c,candidateId:`rm-prior:${field.id}:${i}`}));
  const key=(c:Candidate)=>JSON.stringify([c.rawValue,c.anchorIds]);
  const replaced=new Set(field.candidates.flatMap((c,i)=>rebuilt[i]?[key(c)]:[]));
  const additions=rebuilt.flatMap(c=>c?[{...c,candidateId:`rm-clause:${sha256(JSON.stringify([field.fieldId,c])).slice(0,32)}`}]:[]);
  const originals=[...prior.filter(c=>!additions.some(a=>a.candidateId===c.candidateId)),...additions];
  return {...field,rawValue:candidates.length===1?candidates[0]!.rawValue:field.rawValue,normalizedValue:candidates.length===1?candidates[0]!.normalizedValue:field.normalizedValue,
    candidates,anchorIds:unique(candidates.flatMap(c=>c.anchorIds)),
    semanticFilter:{version:field.semanticFilter?.version??'azure-grounded-fields-v2',model:field.semanticFilter?.model??'source-layout',state:'completed',originalCandidates:originals,
      decisions:originals.map(c=>({candidateId:c.candidateId,decision:additions.some(a=>a.candidateId===c.candidateId)?'selected':replaced.has(key(c))?'rejected':
        field.semanticFilter?.decisions.find(d=>d.candidateId===c.candidateId)?.decision??'uncertain',anchorIds:c.anchorIds,pageNumbers:c.pageNumbers})),
      reasonCodes:unique([...(field.semanticFilter?.reasonCodes??[]),clauseVersion])}};
}
const unique=<T>(items:T[])=>[...new Set(items)];
const compact=(text:string)=>text.replace(/\s+/gu,' ').trim();
const bilingualContinuation=(full:string,part:string)=>{const prefix=part.replace(/\s*\/\s*$/u,'');return full.startsWith(prefix)&&/^\s*\/\s*\p{Script=Han}/u.test(full.slice(prefix.length));};
const captions:Record<string,{role:string;pattern:RegExp}>={
  cgt_field_32:{role:'rm_guarantor',pattern:/^RE GUARANTEE GIVEN BY\s*[:：]?\s+(.+)$/iu},
  cgt_field_34:{role:'rm_guaranteed_company',pattern:/^TO SECURE THE ACCOUNT OF\s*[:：]?\s+(.+)$/iu},
  cgt_field_35:{role:'rm_bank_entity',pattern:/^TO\s*[:：]?\s+((?:HSBC\b|The Hongkong and Shanghai Banking Corporation\b).+)$/iu},
  cgt_field_37:{role:'rm_relationship_manager',pattern:/^(?:NAME OF RM|RM Name|Relationship Manager Name|Name of Relationship Manager|客户经理名称|客户经理姓名)\s*[:：]\s*(.+)$/iu},
};

/** Recover literal RM captions omitted by the model, and select complete marked
 * option paragraphs instead of concatenating overlapping OCR/native versions.
 * Only this material owns these values. Originals and manual facts are retained. */
export function recoverRmSourceFields(input:Input):{fields:DocumentFieldObservation[];anchors:EvidenceAnchor[]} {
  const definitions=new Map(input.definitions.filter(d=>d.taxonomyIds?.includes('cgt_rm')&&d.recipe.mode==='cloud_grounded_extract').map(d=>[d.id,d]));
  const fields=input.fields.filter(f=>definitions.has(f.fieldId));
  if(!fields.length||!input.pages.length||new Set(input.pages.map(p=>p.scope.sourceSha256)).size!==1)return {fields:input.fields,anchors:input.anchors};
  const recovered=new Map<string,Candidate[]>(),anchors=[...input.anchors];
  const optionPages=new Set<number>(),clausePages=new Map<number,ClausePage>();
  for(const page of input.pages){
    const n=page.page.page_number,owners=input.logicalDocuments.filter(d=>d.pageNumbers.includes(n));
    if(page.status==='failed'||page.scope.sourceFormat==='docx'||owners.length!==1||owners[0]!.labelId!=='cgt_rm'||
      !['candidate','confirmed'].includes(owners[0]!.status)||fields.some(f=>f.documentVersionId!==page.scope.documentVersionId||f.parseRevision!==page.scope.parseRevision))continue;
    const lines=directorFormLines(page).filter(l=>!page.conflicts.some(c=>c.region_ids.includes(l.region.region_id)));
    // Every validated region separately: identical layers must stay addressable.
    clausePages.set(n,{lines:new Map(page.regions.flatMap(region=>directorFormLines({...page,regions:[region]})).map(l=>[l.region.region_id,l])),
      conflicted:new Set(page.conflicts.flatMap(c=>c.region_ids))});
    const add=(id:string,value:string,region:DocumentRegion)=>{
      if(!value||!region.raw_text?.includes(value)||value.length>2000||/<[^>]*>/u.test(value))return;
      let own:EvidenceAnchor[],ctx:EvidenceAnchor[];
      try{
        own=anchorsForText(page.page,[region],value);ctx=anchorsForText(page.page,[region],region.raw_text);
        if(own.length!==1||!ctx.length||[...own,...ctx].some(a=>a.localization_status==='unavailable'||a.localization_status==='ambiguous'))return;
        for(const a of [...own,...ctx])validateAnchorSource(a,page.page,page.regions);
      }catch{return;}
      const candidate:Candidate={rawValue:value,normalizedValue:value,displayValue:value,anchorIds:own.map(a=>a.anchor_id),
        contextText:region.raw_text,contextAnchorIds:ctx.map(a=>a.anchor_id),pageNumbers:[n]};
      const values=recovered.get(id)??[],prior=values.find(c=>compact(c.rawValue)===compact(value));
      if(prior){prior.anchorIds=unique([...prior.anchorIds,...candidate.anchorIds]);prior.contextAnchorIds=unique([...(prior.contextAnchorIds??[]),...(candidate.contextAnchorIds??[])]);prior.pageNumbers=unique([...prior.pageNumbers,n]);}
      else values.push(candidate);
      recovered.set(id,values);anchors.push(...own,...ctx);
    };
    for(const [id,caption] of Object.entries(captions)){
      const definition=definitions.get(id);if(definition?.roleEvidence?.role!==caption.role)continue;
      // Complete labelled OCR lines take priority over shorter native font runs
      // (e.g. an English name followed by a separate Chinese font run).
      const matches=lines.flatMap(line=>{
        const match=caption.pattern.exec(line.text),value=match?.[1]?.trim();
        return value&&value.length<=300&&!/^[\s_./-]+$/u.test(value)&&textFieldRoleEvidence(line.text,value,definition)==='supported'?[{line,value}]:[];
      });
      for(const match of matches){
        if(matches.some(other=>other!==match&&other.value!==match.value&&bilingualContinuation(other.value,match.value)&&Math.abs(other.line.box.y-match.line.box.y)<Math.max(other.line.box.height,match.line.box.height)))continue;
        add(id,match.value,match.line.region);
      }
    }
    if(!definitions.get('cgt_field_36')?.aliases.includes('[SELECTED] (a)'))continue;
    // A full OCR paragraph is the authoritative span here. Native fragments
    // and line OCR remain evidence, but cannot be concatenated into a duplicate.
    const options=directorFormLines({...page,regions:page.regions.filter(r=>r.source==='vl_ocr')}).filter(l=>!page.conflicts.some(c=>c.region_ids.includes(l.region.region_id))&&/^\[(?:NOT )?SELECTED\]\s*\([ab]\)\s+\S/iu.test(l.text)&&
      (l.text.match(/\[(?:NOT )?SELECTED\]/giu)?.length??0)===1&&!/\([cde]\)/iu.test(l.text));
    if(!options.length)continue;
    const selected=options.filter(l=>/^\[SELECTED\]/iu.test(l.text));
    for(const line of selected)add('cgt_field_36',line.text,line.region);
    // Only replace the page's broad model quote after every selected paragraph
    // is locatable. A clear pair of unselected options supports an empty result.
    if(selected.length&&selected.every(l=>recovered.get('cgt_field_36')?.some(c=>c.rawValue===l.text&&c.pageNumbers.includes(n)))||
      !selected.length&&['a','b'].every(letter=>options.some(l=>new RegExp(`^\\[NOT SELECTED\\]\\s*\\(${letter}\\)`,'iu').test(l.text))))optionPages.add(n);
  }
  const byAnchor=new Map(anchors.map(a=>[a.anchor_id,a]));
  const result=input.fields.map((field):DocumentFieldObservation=>{
    if(field.fieldId==='cgt_rm_clauses')return field.humanRevisionId?field:dedupeClauseField(field,clausePages,byAnchor,definitions.get(field.fieldId));
    const added=recovered.get(field.fieldId)??[],option=field.fieldId==='cgt_field_36';
    if(field.humanRevisionId||!added.length&&(!option||!optionPages.size))return field;
    const superseded=(c:Candidate)=>{
      if(option)return c.pageNumbers.length>0&&c.pageNumbers.every(n=>optionPages.has(n));
      return added.some(a=>compact(a.rawValue)===compact(c.rawValue)||bilingualContinuation(a.rawValue,c.rawValue))&&
        c.anchorIds.length>0&&c.anchorIds.every(id=>{
          const anchor=byAnchor.get(id),page=anchor&&input.pages.find(p=>p.page.page_asset_id===anchor.page_asset_id);
          if(!anchor||!page)return false;try{validateAnchorSource(anchor,page.page,page.regions);return true;}catch{return false;}
        });
    };
    const candidates=[...field.candidates.filter(c=>!superseded(c)),...added];
    const prior=field.semanticFilter?.originalCandidates??field.candidates.map((c,i)=>({...c,candidateId:`rm-prior:${field.id}:${i}`}));
    const additions=added.map(c=>({...c,candidateId:`rm:${sha256(JSON.stringify([field.fieldId,c])).slice(0,32)}`}));
    const originals=[...prior.filter(c=>!additions.some(a=>a.candidateId===c.candidateId)),...additions];
    return {...field,status:'uncertain',rawValue:candidates.length===1?candidates[0]!.rawValue:null,normalizedValue:candidates.length===1?candidates[0]!.normalizedValue:null,
      candidates,anchorIds:unique(candidates.flatMap(c=>c.anchorIds)),pageNumbers:unique(candidates.flatMap(c=>c.pageNumbers)),
      coverageGaps:unique([...field.coverageGaps.filter(g=>g!=='field_not_found_in_processed_scope'),'entity_candidate_requires_confirmation']),
      semanticFilter:{version:field.semanticFilter?.version??'azure-grounded-fields-v2',model:field.semanticFilter?.model??'source-layout',state:'completed',originalCandidates:originals,
        decisions:originals.map(c=>({candidateId:c.candidateId,decision:additions.some(a=>a.candidateId===c.candidateId)?'selected':superseded(c)?'rejected':field.semanticFilter?.decisions.find(d=>d.candidateId===c.candidateId)?.decision??'uncertain',anchorIds:c.anchorIds,pageNumbers:c.pageNumbers})),
        reasonCodes:unique([...(field.semanticFilter?.reasonCodes??[]),version])}};
  });
  return {fields:result,anchors:[...new Map(anchors.map(a=>[a.anchor_id,a])).values()]};
}
