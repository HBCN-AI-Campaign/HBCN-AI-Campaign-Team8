import test from 'node:test';
import assert from 'node:assert/strict';
import { loadConfig } from '../packages/server/src/runtime/config.js';

const base = {
  P1_MODE: 'local', P1_INSTANCE_ID: 'team9-adapt', P1_ORIGIN: 'http://127.0.0.1:8323', P1_PORT: '8322',
  P1_SESSION_SECRET: 'x'.repeat(32), P1_REDIS_URL: 'redis://127.0.0.1:16381/0',
  P1_DATABASE_URL: 'postgresql://api:secret@127.0.0.1:15440/hsbc_p1',
  P1_WORKER_DATABASE_URL: 'postgresql://worker:secret@127.0.0.1:15440/hsbc_p1',
  P1_CHECKPOINT_DATABASE_URL: 'postgresql://checkpoint:secret@127.0.0.1:15440/hsbc_p1',
  P1_MIGRATION_DATABASE_URL: 'postgresql://migration:secret@127.0.0.1:15440/hsbc_p1',
} as NodeJS.ProcessEnv;

test('database name defaults to hsbc_p1 for existing local configurations', () => {
  assert.equal(loadConfig(base).databaseName, 'hsbc_p1');
});

test('an explicit isolated database name is accepted consistently across roles', () => {
  const env: NodeJS.ProcessEnv = { ...base, P1_DATABASE_NAME: 'hsbc_team9_adapt' };
  for (const key of ['P1_DATABASE_URL', 'P1_WORKER_DATABASE_URL', 'P1_CHECKPOINT_DATABASE_URL', 'P1_MIGRATION_DATABASE_URL']) {
    env[key] = env[key]!.replace('/hsbc_p1', '/hsbc_team9_adapt');
  }
  assert.equal(loadConfig(env, 'worker').databaseName, 'hsbc_team9_adapt');
});

test('local database URLs must all target the explicitly selected database', () => {
  assert.throws(() => loadConfig({ ...base, P1_DATABASE_NAME: 'hsbc_team9_adapt' }), /local_database_isolation_required/);
  assert.throws(() => loadConfig({ ...base, P1_DATABASE_NAME: 'hsbc_team9_adapt', P1_MIGRATION_DATABASE_URL: base.P1_MIGRATION_DATABASE_URL!.replace('/hsbc_p1', '/other') }), /local_database_isolation_required/);
});

test('local object root enables uploads without an OSS bucket', () => {
  assert.equal(loadConfig({...base, P1_LOCAL_OBJECT_ROOT: '/tmp/team9-objects'}).upload.enabled, true);
  assert.equal(loadConfig(base).upload.enabled, false);
  assert.equal(loadConfig({...base, P1_OSS_BUCKET: 'logical-local'}).upload.enabled, true);
});
