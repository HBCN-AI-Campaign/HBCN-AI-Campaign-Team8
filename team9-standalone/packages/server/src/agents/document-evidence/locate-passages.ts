import { z } from 'zod';
import type { CaseAssistEvidenceReference, CaseAssistEvidenceRequest, CaseAssistToolCall } from '@hsbc/contracts/case-assistant';

/** Port to the document tools. The agent sees tool names and results, never transport, credentials or delegation ids. */
export interface EvidenceToolPort {
  call(name:'search_evidence'|'get_evidence',args:Record<string,unknown>):Promise<{ok:true;value:Record<string,unknown>}|{ok:false;code:string}>;
}
export interface LocatedPassages {references:CaseAssistEvidenceReference[];tools:CaseAssistToolCall[];errorCode:string|null}

const MAX_LOCATIONS=3;
const id=z.string().min(1).max(200);
const SearchResultSchema=z.object({matches:z.array(z.object({
  reason:z.string(),
  chunk:z.object({id,documentVersionId:z.uuid(),parseRevision:z.uuid(),text:z.string(),textSha256:z.string().regex(/^[a-f0-9]{64}$/),
    pageNumbers:z.array(z.number().int().positive()),anchorIds:z.array(id),sourceNodeIds:z.array(id).optional()}),
})).max(1000)});
const AnchorEvidenceSchema=z.object({anchor:z.object({anchor_id:id}),scope:z.object({parseRevision:z.uuid()})});
const SourceNodeEvidenceSchema=z.object({parseRevision:z.uuid(),node:z.object({}).passthrough()});

const terms=(text:string)=>[...new Set(text.toLowerCase().normalize('NFKC').split(/[\s,.;:()\[\]，。；：、（）]+/u).filter(term=>term.length>=2))];
/** A passage's text is its anchored blocks joined by line breaks. When that layout holds, the block that best
 * matches the query is chosen; otherwise the passage's first anchor stands for it. */
export function bestAnchor(chunk:{text:string;anchorIds:string[]},query:string):string|undefined {
  const lines=chunk.text.split('\n');
  if(lines.length!==chunk.anchorIds.length||lines.length<2)return chunk.anchorIds[0];
  const wanted=query.trim().toLowerCase().normalize('NFKC'),words=terms(query);
  const score=(line:string)=>{
    const text=line.trim().toLowerCase().normalize('NFKC');
    if(!text)return -1;
    if(wanted.includes(text)||text.includes(wanted))return 1000+text.length;
    return words.filter(word=>text.includes(word)).length;
  };
  let best=0;lines.forEach((line,index)=>{if(score(line)>score(lines[best]!))best=index;});
  return score(lines[best]!)>0?chunk.anchorIds[best]:chunk.anchorIds[0];
}

/** Finds where the requested passage sits in one file: one search, then each hit is confirmed at its anchor.
 * Returns references only; the text the tools return is dropped here and never leaves the agent. */
export async function locatePassages(request:CaseAssistEvidenceRequest,tools:EvidenceToolPort,now:()=>number=()=>performance.now()):Promise<LocatedPassages> {
  const calls:CaseAssistToolCall[]=[];
  const scope={caseId:request.caseId,revision:request.revision,documentId:request.documentId,parseRevision:request.parseRevision};
  const call=async<T>(name:'search_evidence'|'get_evidence',args:Record<string,unknown>,read:(value:Record<string,unknown>)=>{result:T;count:number}):Promise<T|null>=>{
    const started=now();
    let outcome:Awaited<ReturnType<EvidenceToolPort['call']>>;
    try{outcome=await tools.call(name,args);}catch{outcome={ok:false,code:'tool_unreachable'};}
    const durationMs=Math.max(0,Math.round(now()-started));
    if(outcome.ok){
      try{const {result,count}=read(outcome.value);calls.push({tool:name,status:'completed',durationMs,resultCount:count,errorCode:null});return result;}
      catch{outcome={ok:false,code:'tool_result_invalid'};}
    }
    calls.push({tool:name,status:'failed',durationMs,resultCount:0,errorCode:outcome.code});
    return null;
  };

  const matches=await call('search_evidence',{...scope,query:request.query},value=>{const parsed=SearchResultSchema.parse(value);return {result:parsed.matches,count:parsed.matches.length};});
  if(!matches)return {references:[],tools:calls,errorCode:calls[0]!.errorCode};
  // Direct hits first; chunks pulled in only as dependencies of a hit come after.
  const ordered=[...matches.filter(m=>m.reason!=='mandatory_dependency'),...matches.filter(m=>m.reason==='mandatory_dependency')];
  const seen=new Set<string>(),picked:Array<typeof matches[number]['chunk']>=[];
  for(const {chunk} of ordered){
    if(picked.length>=MAX_LOCATIONS)break;
    if(seen.has(chunk.id)||chunk.documentVersionId!==request.documentId||chunk.parseRevision!==request.parseRevision||!chunk.pageNumbers[0])continue;
    if(!chunk.anchorIds[0]&&!chunk.sourceNodeIds?.[0])continue;
    seen.add(chunk.id);picked.push(chunk);
  }

  const references:CaseAssistEvidenceReference[]=[];
  for(const chunk of picked){
    const pageNumber=chunk.pageNumbers[0]!,anchorId=bestAnchor(chunk,request.query);
    const confirmed=anchorId
      ?await call('get_evidence',{...scope,pageNumber,anchorId},value=>{const e=AnchorEvidenceSchema.parse(value);const ok=e.anchor.anchor_id===anchorId&&e.scope.parseRevision===request.parseRevision;return {result:ok,count:ok?1:0};})
      :await call('get_evidence',{...scope,sourceNodeId:chunk.sourceNodeIds![0]},value=>{const e=SourceNodeEvidenceSchema.parse(value);const ok=e.parseRevision===request.parseRevision;return {result:ok,count:ok?1:0};});
    if(!confirmed)continue;
    references.push({documentId:request.documentId,parseRevision:request.parseRevision,chunkId:chunk.id,pageNumber,
      ...(anchorId?{anchorId}:{sourceNodeId:chunk.sourceNodeIds![0]!}),textSha256:chunk.textSha256});
  }
  const failed=calls.find(c=>c.status==='failed');
  return {references,tools:calls,errorCode:picked.length&&!references.length&&failed?failed.errorCode:null};
}
