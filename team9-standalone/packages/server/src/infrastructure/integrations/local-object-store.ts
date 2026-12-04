import { createHash, createHmac, randomUUID, timingSafeEqual } from 'node:crypto';
import { mkdir, readFile, readdir, unlink, writeFile } from 'node:fs/promises';
import { isAbsolute, join } from 'node:path';
import type { FastifyInstance } from 'fastify';
import { AppError } from '../../shared/errors.js';
import { ServiceError } from './http.js';
import type { ObjectStore, ObjectVersion, SignedPost } from './oss.js';

export const LOCAL_UPLOAD_PATH = '/api/local-object-upload';
const mimeTypes = new Set(['application/pdf', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'image/png', 'image/jpeg']);
const digest = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
type Metadata = { key: string; versionId: string; size: number; lastModified: string; sha256: string; contentType: string };
type Policy = { key: string; size: number; contentType: string; expiresAt: number; nonce: string };
export interface LocalObjectStoreConfig {
  root: string;
  publicOrigin: string;
  allowedOrigin: string;
  prefix: string;
  secret: string;
  maxBytes: number;
  ttlSeconds: number;
}

/** Local transport for the existing ObjectStore contract. Native authorization,
 * upload verification, registration, and case ownership remain upstream. */
export class LocalObjectStore implements ObjectStore {
  readonly uploadUrl: string;
  readonly maxRequestBytes: number;
  constructor(readonly config: LocalObjectStoreConfig) {
    for (const origin of [config.publicOrigin, config.allowedOrigin]) {
      const url = new URL(origin);
      if (url.origin !== origin || url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) throw new ServiceError('local_store_requires_loopback');
    }
    if (!isAbsolute(config.root) || config.secret.length < 32 || !Number.isSafeInteger(config.maxBytes) || config.maxBytes <= 0 || !Number.isFinite(config.ttlSeconds) || config.ttlSeconds <= 0) throw new ServiceError('local_store_invalid_configuration');
    if (!/^[a-zA-Z0-9][a-zA-Z0-9/_-]*\/$/.test(config.prefix) || config.prefix.includes('..')) throw new ServiceError('oss_invalid_prefix');
    this.uploadUrl = config.publicOrigin + LOCAL_UPLOAD_PATH;
    this.maxRequestBytes = config.maxBytes + 64 * 1024;
  }
  private key(key: string) {
    if (typeof key !== 'string' || key.length > 2048 || !key.startsWith(this.config.prefix) || key.includes('..') || key.includes('\\') || /[\x00-\x1f\x7f]/.test(key)) throw new ServiceError('oss_invalid_key');
    return join(this.config.root, digest(key));
  }
  private version(versionId: string) {
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(versionId)) throw new ServiceError('oss_versioning_required');
    return versionId;
  }
  private signature(policy: string) { return createHmac('sha256', this.config.secret).update(policy).digest('hex'); }
  async sign(key: string, size: number, expiresAt: Date, contentType = 'application/pdf'): Promise<SignedPost> {
    this.key(key);
    if (!mimeTypes.has(contentType)) throw new ServiceError('upload_unsupported_type');
    if (!Number.isSafeInteger(size) || size <= 0 || size > this.config.maxBytes) throw new ServiceError('upload_size_exceeded');
    const expiry = Math.min(expiresAt.getTime(), Date.now() + this.config.ttlSeconds * 1000);
    if (!Number.isFinite(expiry) || expiry <= Date.now()) throw new ServiceError('upload_expired');
    const policy = Buffer.from(JSON.stringify({ key, size, contentType, expiresAt: expiry, nonce: randomUUID() } satisfies Policy)).toString('base64url');
    return { host: this.uploadUrl, expiresAt: new Date(expiry).toISOString(), fields: { key, 'Content-Type': contentType, policy, signature: this.signature(policy) } };
  }
  private decode(fields: Record<string, string>): Policy {
    if (typeof fields.policy !== 'string' || fields.policy.length > 8192 || !/^[0-9a-f]{64}$/.test(fields.signature ?? '')) throw new ServiceError('local_upload_signature_invalid');
    if (!timingSafeEqual(Buffer.from(fields.signature, 'hex'), Buffer.from(this.signature(fields.policy), 'hex'))) throw new ServiceError('local_upload_signature_invalid');
    let value: Policy;
    try { value = JSON.parse(Buffer.from(fields.policy, 'base64url').toString('utf8')) as Policy; } catch { throw new ServiceError('local_upload_signature_invalid'); }
    this.key(value.key);
    if (fields.key !== value.key || fields['Content-Type'] !== value.contentType || !mimeTypes.has(value.contentType) || !Number.isSafeInteger(value.size) || value.size <= 0 || value.size > this.config.maxBytes) throw new ServiceError('local_upload_signature_invalid');
    if (!Number.isFinite(value.expiresAt) || value.expiresAt <= Date.now()) throw new ServiceError('upload_expired');
    return value;
  }
  async acceptUpload(fields: Record<string, string>, bytes: Buffer, contentType: string): Promise<ObjectVersion & { sha256: string }> {
    const policy = this.decode(fields);
    if (bytes.length !== policy.size || bytes.length > this.config.maxBytes) throw new ServiceError('upload_size_mismatch');
    if (contentType && contentType !== policy.contentType) throw new ServiceError('upload_unsupported_type');
    const metadata = await this.store(policy.key, bytes, policy.contentType);
    return { ...this.project(metadata), sha256: metadata.sha256 };
  }
  private project(value: Metadata): ObjectVersion { return { versionId: value.versionId, size: value.size, lastModified: new Date(value.lastModified) }; }
  private async metadata(key: string, versionId: string): Promise<Metadata> {
    const directory = this.key(key), id = this.version(versionId);
    let result: Metadata;
    try { result = JSON.parse(await readFile(join(directory, `${id}.json`), 'utf8')) as Metadata; }
    catch (error) { if ((error as NodeJS.ErrnoException).code === 'ENOENT') throw new ServiceError('oss_not_found'); throw new ServiceError('oss_invalid_metadata'); }
    if (result.key !== key || result.versionId !== id || !Number.isSafeInteger(result.size) || result.size <= 0 || !/^[0-9a-f]{64}$/.test(result.sha256) || !Number.isFinite(Date.parse(result.lastModified))) throw new ServiceError('oss_invalid_metadata');
    return result;
  }
  private async store(key: string, bytes: Buffer, contentType: string): Promise<Metadata> {
    const directory = this.key(key), versionId = randomUUID();
    await mkdir(directory, { recursive: true });
    const value: Metadata = { key, versionId, size: bytes.length, lastModified: new Date().toISOString(), sha256: digest(bytes), contentType };
    // Each new version has a distinct name. Completed metadata is the visibility marker.
    await writeFile(join(directory, `${versionId}.data`), bytes, { flag: 'wx' });
    await writeFile(join(directory, `${versionId}.json`), JSON.stringify(value), { flag: 'wx' });
    return value;
  }
  async head(key: string, versionId?: string): Promise<ObjectVersion> {
    if (versionId) return this.project(await this.metadata(key, versionId));
    const versions = await this.versions(key);
    if (!versions.length) throw new ServiceError('oss_not_found');
    return versions[0]!;
  }
  async read(key: string, versionId: string, maxBytes: number, range?: { start: number; end: number }): Promise<Buffer> {
    const value = await this.metadata(key, versionId);
    if (!Number.isSafeInteger(maxBytes) || maxBytes <= 0) throw new ServiceError('upload_size_exceeded');
    if (range && (!Number.isSafeInteger(range.start) || !Number.isSafeInteger(range.end) || range.start < 0 || range.end < range.start || range.end >= value.size)) throw new ServiceError('range_not_satisfiable');
    const expected = range ? range.end - range.start + 1 : value.size;
    if (expected > maxBytes) throw new ServiceError('upload_size_exceeded');
    let bytes: Buffer;
    try { bytes = await readFile(join(this.key(key), `${this.version(versionId)}.data`)); }
    catch (error) { if ((error as NodeJS.ErrnoException).code === 'ENOENT') throw new ServiceError('oss_not_found'); throw error; }
    if (bytes.length !== value.size || digest(bytes) !== value.sha256) throw new ServiceError('local_object_integrity_failed');
    return range ? bytes.subarray(range.start, range.end + 1) : bytes;
  }
  async versions(key: string): Promise<ObjectVersion[]> {
    let entries: string[];
    try { entries = await readdir(this.key(key)); }
    catch (error) { if ((error as NodeJS.ErrnoException).code === 'ENOENT') return []; throw error; }
    const values = await Promise.all(entries.filter(name => /^[0-9a-f-]{36}\.json$/.test(name)).map(name => this.metadata(key, name.slice(0, -5))));
    return values.sort((a, b) => b.lastModified.localeCompare(a.lastModified) || b.versionId.localeCompare(a.versionId)).map(value => this.project(value));
  }
  async deleteVersion(key: string, versionId: string): Promise<void> {
    await this.metadata(key, versionId);
    const base = join(this.key(key), this.version(versionId));
    await unlink(`${base}.json`);
    await unlink(`${base}.data`);
  }
  async put(key: string, bytes: Buffer, contentType: 'image/png' | 'application/json' | 'application/pdf'): Promise<ObjectVersion> {
    this.key(key);
    if (!key.startsWith(`${this.config.prefix}derived/`) || !['image/png', 'application/json', 'application/pdf'].includes(contentType) || !bytes.length || bytes.length > 64 * 1024 * 1024) throw new ServiceError('derived_object_invalid');
    return this.project(await this.store(key, bytes, contentType));
  }
}

export function registerLocalObjectStoreRoutes(app: FastifyInstance, store: LocalObjectStore): void {
  // Encapsulation keeps this parser/limit away from the native JSON endpoints.
  app.register(async local => {
    local.addContentTypeParser(/^multipart\/form-data(?:;|$)/, { parseAs: 'buffer', bodyLimit: store.maxRequestBytes }, (_request, body, done) => done(null, body));
    local.post(LOCAL_UPLOAD_PATH, { bodyLimit: store.maxRequestBytes }, async (request, reply) => {
      const origin = request.headers.origin;
      if (origin && origin !== store.config.allowedOrigin) throw new AppError(403, 'local_upload_origin_invalid');
      if (origin) reply.header('Access-Control-Allow-Origin', origin).header('Vary', 'Origin').header('Access-Control-Expose-Headers', 'x-oss-version-id,x-oss-request-id');
      try {
        if (!Buffer.isBuffer(request.body)) throw new ServiceError('local_upload_form_invalid');
        const form = await new Request(store.uploadUrl, { method: 'POST', headers: { 'Content-Type': request.headers['content-type'] ?? '' }, body: new Uint8Array(request.body) }).formData();
        const fields: Record<string, string> = {};
        for (const name of ['key', 'Content-Type', 'policy', 'signature']) {
          const value = form.get(name);
          if (form.getAll(name).length !== 1 || typeof value !== 'string') throw new ServiceError('local_upload_form_invalid');
          fields[name] = value;
        }
        const file = form.get('file');
        if (form.getAll('file').length !== 1 || !(file instanceof File) || [...form.keys()].some(name => !['key', 'Content-Type', 'policy', 'signature', 'file'].includes(name))) throw new ServiceError('local_upload_form_invalid');
        const result = await store.acceptUpload(fields, Buffer.from(await file.arrayBuffer()), file.type);
        return reply.code(201).header('x-oss-version-id', result.versionId).header('x-oss-request-id', randomUUID()).send(result);
      } catch (error) {
        if (error instanceof ServiceError) throw new AppError(error.code === 'upload_expired' || error.code === 'local_upload_signature_invalid' ? 403 : 400, error.code);
        if (error instanceof TypeError) throw new AppError(400, 'local_upload_form_invalid');
        throw error;
      }
    });
    // XHR upload progress can cause a CORS preflight even with FormData.
    local.options(LOCAL_UPLOAD_PATH, async (request, reply) => {
      if (request.headers.origin !== store.config.allowedOrigin) throw new AppError(403, 'local_upload_origin_invalid');
      return reply.code(204).header('Access-Control-Allow-Origin', store.config.allowedOrigin).header('Vary', 'Origin').header('Access-Control-Allow-Methods', 'POST, OPTIONS').header('Access-Control-Allow-Headers', 'content-type').send();
    });
  });
}
