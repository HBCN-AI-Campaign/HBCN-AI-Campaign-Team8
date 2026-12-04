import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import Fastify from 'fastify';
import { LocalObjectStore, registerLocalObjectStoreRoutes, type LocalObjectStoreConfig } from '../packages/server/src/infrastructure/integrations/local-object-store.js';
import { AppError } from '../packages/server/src/shared/errors.js';

async function fixture() {
  const root = await mkdtemp(join(tmpdir(), 'light-real-object-'));
  const config: LocalObjectStoreConfig = { root, publicOrigin: 'http://127.0.0.1:8022', allowedOrigin: 'http://127.0.0.1:5192', prefix: 'p1/light/', secret: 'test-only-secret-'.repeat(3), maxBytes: 1024, ttlSeconds: 300 };
  const store = new LocalObjectStore(config), app = Fastify();
  app.setErrorHandler((error, _request, reply) => {
    const native = error as Error & { statusCode?: number };
    return reply.code(error instanceof AppError ? error.status : native.statusCode ?? 500).send({ error: error instanceof AppError ? error.code : native.message });
  });
  registerLocalObjectStoreRoutes(app, store);
  await app.ready();
  return { root, config, store, app, cleanup: async () => { await app.close(); await rm(root, { recursive: true, force: true }); } };
}
async function multipart(fields: Record<string, string>, bytes: Buffer, mime = 'application/pdf') {
  const form = new FormData();
  for (const [name, value] of Object.entries(fields)) form.append(name, value);
  form.append('file', new Blob([new Uint8Array(bytes)], { type: mime }), 'source.pdf');
  const request = new Request('http://127.0.0.1:8022/api/local-object-upload', { method: 'POST', body: form });
  return { payload: Buffer.from(await request.arrayBuffer()), headers: { 'content-type': request.headers.get('content-type')!, origin: 'http://127.0.0.1:5192' } };
}
const key = 'p1/light/uploads/case/document.pdf';

test('native signed multipart stores real bytes, SHA256, version and range', async () => {
  const f = await fixture();
  try {
    const bytes = Buffer.from('%PDF-1.7\nactual local bytes\n%%EOF');
    const ticket = await f.store.sign(key, bytes.length, new Date(Date.now() + 60_000));
    const response = await f.app.inject({ method: 'POST', url: '/api/local-object-upload', ...await multipart(ticket.fields, bytes) });
    assert.equal(response.statusCode, 201, response.body);
    const id = response.headers['x-oss-version-id'] as string;
    const hash = createHash('sha256').update(bytes).digest('hex');
    assert.equal(response.json().sha256, hash);
    assert.equal(response.headers['access-control-allow-origin'], f.config.allowedOrigin);
    assert.equal((await f.store.head(key, id)).size, bytes.length);
    assert.deepEqual(await f.store.read(key, id, 1024), bytes);
    assert.deepEqual(await f.store.read(key, id, 4, { start: 2, end: 5 }), bytes.subarray(2, 6));
    const directory = join(f.root, createHash('sha256').update(key).digest('hex'));
    assert.deepEqual(await readFile(join(directory, `${id}.data`)), bytes);
    assert.equal(JSON.parse(await readFile(join(directory, `${id}.json`), 'utf8')).sha256, hash);
  } finally { await f.cleanup(); }
});

test('same key gets immutable versions and deleting one preserves the other', async () => {
  const f = await fixture();
  try {
    const ticket = await f.store.sign(key, 3, new Date(Date.now() + 60_000));
    const first = await f.store.acceptUpload(ticket.fields, Buffer.from('one'), 'application/pdf');
    const second = await f.store.acceptUpload(ticket.fields, Buffer.from('two'), 'application/pdf');
    assert.notEqual(first.versionId, second.versionId);
    assert.equal((await f.store.versions(key)).length, 2);
    assert.equal((await f.store.read(key, first.versionId, 3)).toString(), 'one');
    assert.equal((await f.store.read(key, second.versionId, 3)).toString(), 'two');
    await f.store.deleteVersion(key, first.versionId);
    await assert.rejects(f.store.head(key, first.versionId), /oss_not_found/);
    assert.equal((await f.store.read(key, second.versionId, 3)).toString(), 'two');
  } finally { await f.cleanup(); }
});

test('changed key, forged signature and wrong origin cannot upload', async () => {
  const f = await fixture();
  try {
    const ticket = await f.store.sign(key, 3, new Date(Date.now() + 60_000));
    for (const fields of [{ ...ticket.fields, key: 'p1/light/uploads/another.pdf' }, { ...ticket.fields, signature: '0'.repeat(64) }]) {
      const response = await f.app.inject({ method: 'POST', url: '/api/local-object-upload', ...await multipart(fields, Buffer.from('one')) });
      assert.equal(response.statusCode, 403, response.body);
    }
    const request = await multipart(ticket.fields, Buffer.from('one'));
    const response = await f.app.inject({ method: 'POST', url: '/api/local-object-upload', ...request, headers: { ...request.headers, origin: 'http://127.0.0.1:5191' } });
    assert.equal(response.statusCode, 403);
    assert.deepEqual(await f.store.versions(key), []);
  } finally { await f.cleanup(); }
});

test('expired capabilities and wrong file length/type are rejected', async () => {
  const f = await fixture();
  try {
    await assert.rejects(f.store.sign(key, 3, new Date(Date.now() - 1)), /upload_expired/);
    const ticket = await f.store.sign(key, 3, new Date(Date.now() + 60_000));
    await assert.rejects(f.store.acceptUpload(ticket.fields, Buffer.from('four'), 'application/pdf'), /upload_size_mismatch/);
    await assert.rejects(f.store.acceptUpload(ticket.fields, Buffer.from('one'), 'image/png'), /upload_unsupported_type/);
    const short = new LocalObjectStore({ ...f.config, ttlSeconds: 0.02 });
    const shortTicket = await short.sign(key, 3, new Date(Date.now() + 60_000));
    await new Promise(resolve => setTimeout(resolve, 40));
    await assert.rejects(short.acceptUpload(shortTicket.fields, Buffer.from('one'), 'application/pdf'), /upload_expired/);
    assert.deepEqual(await f.store.versions(key), []);
  } finally { await f.cleanup(); }
});

test('limits and path components cannot escape the private root', async () => {
  const f = await fixture();
  try {
    await assert.rejects(f.store.sign('../outside.pdf', 3, new Date(Date.now() + 60_000)), /oss_invalid_key/);
    await assert.rejects(f.store.sign('p1/light/../outside.pdf', 3, new Date(Date.now() + 60_000)), /oss_invalid_key/);
    await assert.rejects(f.store.sign(key, 1025, new Date(Date.now() + 60_000)), /upload_size_exceeded/);
    await assert.rejects(f.store.read(key, '../escape', 10), /oss_versioning_required/);
    const response = await f.app.inject({ method: 'POST', url: '/api/local-object-upload', headers: { 'content-type': 'multipart/form-data; boundary=test' }, payload: Buffer.alloc(f.store.maxRequestBytes + 1) });
    assert.equal(response.statusCode, 413);
  } finally { await f.cleanup(); }
});

test('changed bytes on disk are detected before source readback', async () => {
  const f = await fixture();
  try {
    const ticket = await f.store.sign(key, 3, new Date(Date.now() + 60_000));
    const version = await f.store.acceptUpload(ticket.fields, Buffer.from('one'), 'application/pdf');
    const directory = join(f.root, createHash('sha256').update(key).digest('hex'));
    await writeFile(join(directory, `${version.versionId}.data`), 'two');
    await assert.rejects(f.store.read(key, version.versionId, 3), /local_object_integrity_failed/);
  } finally { await f.cleanup(); }
});

test('derived put remains restricted and can be read through the same interface', async () => {
  const f = await fixture();
  try {
    await assert.rejects(f.store.put(key, Buffer.from('{}'), 'application/json'), /derived_object_invalid/);
    const derivedKey = 'p1/light/derived/parse/pages.json';
    const version = await f.store.put(derivedKey, Buffer.from('{"pages":[]}'), 'application/json');
    assert.equal((await f.store.read(derivedKey, version.versionId, 100)).toString(), '{"pages":[]}');
    assert.throws(() => new LocalObjectStore({ ...f.config, publicOrigin: 'http://example.com' }), /local_store_requires_loopback/);
  } finally { await f.cleanup(); }
});

test('native XHR progress preflight is permitted only for the local Team9 origin', async () => {
  const f = await fixture();
  try {
    const ok = await f.app.inject({ method: 'OPTIONS', url: '/api/local-object-upload', headers: { origin: f.config.allowedOrigin } });
    assert.equal(ok.statusCode, 204);
    assert.equal(ok.headers['access-control-allow-methods'], 'POST, OPTIONS');
    const denied = await f.app.inject({ method: 'OPTIONS', url: '/api/local-object-upload', headers: { origin: 'https://external.example' } });
    assert.equal(denied.statusCode, 403);
  } finally { await f.cleanup(); }
});
