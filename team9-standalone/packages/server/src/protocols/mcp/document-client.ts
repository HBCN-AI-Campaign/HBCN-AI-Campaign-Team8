import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { z } from 'zod';

export type DocumentToolCall={ok:true;value:Record<string,unknown>}|{ok:false;code:string};
export interface DocumentToolClient {
  call(name:'search_evidence'|'get_evidence',args:Record<string,unknown>):Promise<DocumentToolCall>;
  close():Promise<void>;
}
const code=z.string().regex(/^[a-z][a-z0-9_]{0,63}$/);

/** Official MCP client over Streamable HTTP. The bearer token names a server-owned delegation, never an actor. */
export async function connectDocumentTools(url:string,token:string,signal:AbortSignal):Promise<DocumentToolClient> {
  const client=new Client({name:'document-evidence-agent',version:'1.0.0'});
  await client.connect(new StreamableHTTPClientTransport(new URL(url),{requestInit:{headers:{Authorization:`Bearer ${token}`},signal}}));
  return {
    async call(name,args){
      const result=await client.callTool({name,arguments:args},{signal});
      if(result.isError){
        const first=Array.isArray(result.content)?result.content[0]:undefined;
        const text=first&&typeof first==='object'&&'text' in first?String(first.text):'';
        return {ok:false,code:code.safeParse(text).success?text:'tool_failed'};
      }
      const value=result.structuredContent;
      return value&&typeof value==='object'?{ok:true,value:value as Record<string,unknown>}:{ok:false,code:'tool_result_invalid'};
    },
    close:()=>client.close(),
  };
}
