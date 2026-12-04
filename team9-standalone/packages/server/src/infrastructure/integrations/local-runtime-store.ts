import type {AppConfig} from '../../runtime/config.js';
import {LocalObjectStore} from './local-object-store.js';

/** Optional transport only for this isolated local instance. */
export function localRuntimeStore(config:AppConfig, env:NodeJS.ProcessEnv=process.env) {
  if (!env.P1_LOCAL_OBJECT_ROOT) return undefined;
  if (config.mode !== 'local') throw new Error('local_store_requires_local_mode');
  return new LocalObjectStore({root:env.P1_LOCAL_OBJECT_ROOT,
    publicOrigin:`http://127.0.0.1:${config.port}`, allowedOrigin:config.origin,
    prefix:config.upload.prefix, secret:env.P1_LOCAL_OBJECT_SECRET ?? '',
    maxBytes:config.upload.maxBytes, ttlSeconds:config.upload.ttlSeconds});
}
