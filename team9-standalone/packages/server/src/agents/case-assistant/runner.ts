import {executeCaseAssistModel,localSourceRef,prepareCaseAssistProjection,restoreDeep} from '../../modules/case-assistant/model.js';
import type {CaseAssistantPorts} from './ports.js';

export async function runCaseAssistant(p:CaseAssistantPorts){
  const step=async<T>(name:'privacy'|'model',run:()=>Promise<T>):Promise<T>=>{
    const started=performance.now();await p.onStep?.(name,'running',null);
    const result=await run();await p.onStep?.(name,'completed',Math.round(performance.now()-started));return result;
  };
  const {privacy,projection,withheld}=await step('privacy',()=>prepareCaseAssistProjection({job:p.job,blocks:p.blocks,config:p.config,ner:p.ner,signal:p.signal,isolatable:p.isolatable}));
  const {output}=await step('model',()=>executeCaseAssistModel({job:p.job,mode:p.mode,privacy,projection,config:p.config,hooks:p.hooks,signal:p.signal,fetcher:p.fetcher}));
  await p.complete(restoreDeep(output,projection),ref=>localSourceRef(ref,projection),withheld);
}
