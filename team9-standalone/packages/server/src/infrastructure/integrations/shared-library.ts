import {createHash} from 'node:crypto';
import type {FastifyInstance, FastifyRequest} from 'fastify';
import {AppError} from '../../shared/errors.js';

const scopes = new Set(['business_rules', 'law', 'project_design']);
type Auth = {requireSession(request:FastifyRequest):Promise<unknown>};
export function registerSharedLibrary(app:FastifyInstance, auth:Auth, env:NodeJS.ProcessEnv=process.env) {
  const base = env.RAG_BASE_URL?.replace(/\/$/, ''), token = env.RAG_SERVICE_TOKEN;
  async function call(path:string, body?:unknown) {
    if (!base || !token) throw new AppError(503, 'shared_library_unavailable');
    const response = await fetch(base + path, {method:body ? 'POST':'GET',
      headers:{Authorization:`Bearer ${token}`, ...(body ? {'Content-Type':'application/json'}:{})},
      body:body ? JSON.stringify(body):undefined, signal:AbortSignal.timeout(120000)});
    if (!response.ok) throw new AppError(response.status >= 500 ? 503 : response.status, 'shared_library_request_failed');
    return response;
  }
  async function catalog() {
    const payload = await (await call('/api/v1/documents')).json() as any;
    return (payload.documents ?? []).filter((d:any)=>scopes.has(d.scope) && d.state !== 'withdrawn');
  }
  async function visible(id:string) {
    if (!/^[a-f0-9-]{36}$/i.test(id)) throw new AppError(404, 'shared_document_not_found');
    const doc = (await catalog()).find((d:any)=>d.id === id);
    if (!doc) throw new AppError(404, 'shared_document_not_found');
    return doc;
  }
  const root = '/api/shared-library';
  app.get(`${root}/documents`, async request=>{
    await auth.requireSession(request);
    return {documents:await catalog(), readOnly:true};
  });
  app.post(`${root}/retrievals`, async request=>{
    await auth.requireSession(request);
    const input = request.body as any;
    if (typeof input?.query !== 'string' || !input.query.trim() || !scopes.has(input.scope ?? 'business_rules')) throw new AppError(422, 'invalid_query');
    const allowed = new Set((await catalog()).filter((d:any)=>d.state==='ready' && d.retrievable && d.chunk_count > 0).map((d:any)=>d.id));
    const result = await (await call('/api/v1/retrievals', {query:input.query, scope:input.scope ?? 'business_rules', sources:['knowledge_base'], purpose:'reference'})).json() as any;
    for (const source of result.sources ?? []) {
      if (!allowed.has(source.document_id)) throw new AppError(502, 'shared_source_not_visible');
      const link = `${root}/documents/${encodeURIComponent(source.document_id)}`;
      source.source_url = link + '/source';
      source.reader_url = link + '/content' + (source.chunk_id ? `?chunk_id=${encodeURIComponent(source.chunk_id)}`:'');
    }
    return result;
  });
  app.get(`${root}/documents/:id/content`, async request=>{
    await auth.requireSession(request);
    const id = (request.params as any).id, doc = await visible(id), chunk = (request.query as any)?.chunk_id;
    if (chunk && !/^[a-f0-9-]{36}$/i.test(chunk)) throw new AppError(422, 'invalid_chunk');
    const result = await (await call(`/api/v1/documents/${id}/content${chunk ? `?chunk_id=${encodeURIComponent(chunk)}`:''}`)).json() as any;
    if ((result.document ?? result).sha256 !== doc.sha256) throw new AppError(409, 'shared_source_version_changed');
    return result;
  });
  app.get(`${root}/documents/:id/source`, async (request, reply)=>{
    await auth.requireSession(request);
    const id = (request.params as any).id, doc = await visible(id);
    const response = await call(`/api/v1/documents/${id}/source`), bytes = Buffer.from(await response.arrayBuffer());
    if (createHash('sha256').update(bytes).digest('hex') !== doc.sha256) throw new AppError(409, 'shared_source_version_changed');
    return reply.header('Content-Type',response.headers.get('content-type') ?? 'application/octet-stream')
      .header('Content-Security-Policy','sandbox').send(bytes);
  });
}
