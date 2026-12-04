/**
 * Local-only bootstrap of the existing Team9 template releases. Default mode is
 * read-only. --execute uses the native service and its unmodified grants,
 * author/approver separation, deterministic trials, and publication receipts.
 * No account/grant, source approval, case, document, or model call is created.
 *
 * node --env-file=<private team9.env> --import tsx scripts/light-bootstrap-rules.ts
 * Add --execute only after the existing native permissions have been verified.
 */
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { readFile } from 'node:fs/promises';
import pg from 'pg';
import { createCorporateGuaranteeManifest } from '@hsbc/contracts/corporate-requirements';
import { createPersonalGuaranteeManifest } from '@hsbc/contracts/personal-requirements';
import { createMixedGuaranteeManifest } from '@hsbc/contracts/mixed-guarantee';
import type { ReviewConfigManifest, ReviewConfigView } from '@hsbc/contracts/review-config';
import { transaction, verifyDatabase } from '@hsbc/server/infrastructure/database/client';
import { requireGrant } from '@hsbc/server/modules/identity/authorization';
import type { Actor } from '@hsbc/server/modules/identity/types';
import { ReviewConfigService, getPublished, validateReviewConfig } from '@hsbc/server/modules/review/configuration';
import { configHash, LocalOpaExecutor } from '@hsbc/server/modules/review/opa';
import { loadConfig } from '@hsbc/server/runtime/config';
import { AppError } from '@hsbc/server/shared/errors';

const makerGrants = ['rule:read', 'rule:propose', 'rule:trial'];
const checkerGrants = ['rule:read', 'rule:approve', 'rule:publish'];
type BootstrapOptions = { execute?: boolean; api?: boolean; credentials?: string; maker?: string; checker?: string; releasePrefix?: string };

async function account(pool: pg.Pool, username: string, required: string[]) {
  const row = (await pool.query(`SELECT p.*, a.username FROM business.principals p
    JOIN auth.accounts a ON a.id=p.account_id WHERE a.username=$1`, [username])).rows[0];
  if (!row) return { username, usable: false, missing: required, actor: null };
  const granted = (await pool.query(`SELECT action FROM business.access_grants
    WHERE person_id=$1 AND case_id IS NULL AND NOT revoked`, [row.person_id])).rows.map(item => String(item.action));
  const usable = Boolean(row.enabled && !row.must_change && row.business_role === 'BCO');
  return { username, usable, missing: required.filter(action => !granted.includes(action)),
    actor: { accountId: row.account_id, personId: row.person_id, authVersion: row.auth_version } as Actor };
}

export async function bootstrapLightRules(options: BootstrapOptions = {}, env: NodeJS.ProcessEnv = process.env) {
  const config = loadConfig(env);
  if (config.mode !== 'local' || config.port !== 8022 || new URL(config.databaseUrl).port !== '15440') throw new Error('light_rule_bootstrap_isolation_required');
  const releasePrefix = options.releasePrefix ?? 'light_20261203';
  if (!/^[a-z][a-z0-9_]{0,47}$/.test(releasePrefix)) throw new Error('invalid_release_prefix');
  const manifests = [
    createCorporateGuaranteeManifest(`${releasePrefix}_corporate`),
    createPersonalGuaranteeManifest(`${releasePrefix}_personal`),
    createMixedGuaranteeManifest(`${releasePrefix}_mixed`),
  ];
  const pool = new pg.Pool({ connectionString: config.databaseUrl, max: 2 });
  try {
    await verifyDatabase(pool, config.instanceId);
    const maker = await account(pool, options.maker ?? 'light.maker', makerGrants);
    const checker = await account(pool, options.checker ?? 'light.checker', checkerGrants);
    const templates = manifests.map(manifest => ({ releaseId: manifest.releaseId, scope: manifest.scope,
      fields: manifest.fields.length, rules: manifest.rules.length, fixtures: manifest.rules.reduce((count, rule) => count + rule.tests.length, 0),
      validation: validateReviewConfig(manifest), manifestHash: configHash(manifest) }));
    const preflight = { mode: options.execute ? 'execute' : 'preflight', instanceId: config.instanceId,
      maker: { username: maker.username, usable: maker.usable, missing: maker.missing },
      checker: { username: checker.username, usable: checker.usable, missing: checker.missing },
      distinctPeople: Boolean(maker.actor && checker.actor && maker.actor.personId !== checker.actor.personId),
      engineConfigured: Boolean(env.P3_OPA_BINARY), templates };
    if (!options.execute) return preflight;
    if (!maker.usable || !checker.usable || maker.missing.length || checker.missing.length || !maker.actor || !checker.actor) throw new Error('native_rule_permissions_missing');
    if (maker.actor.personId === checker.actor.personId) throw new Error('native_rule_author_approver_must_differ');
    if (templates.some(template => !template.validation.valid)) throw new Error('native_rule_template_invalid');
    if (!env.P3_OPA_BINARY) throw new Error('opa_configuration_required');
    // Re-run native identity and permission checks before any rule draft is written.
    await transaction(pool, async db => {
      for (const grant of makerGrants) await requireGrant(db, maker.actor!, grant);
      for (const grant of checkerGrants) await requireGrant(db, checker.actor!, grant);
    });
    if (options.api) {
      if (!options.credentials) throw new Error('private_credential_file_required');
      const credentials = JSON.parse(await readFile(options.credentials, 'utf8')) as Array<{username: string; password: string}>;
      const makerCredential = credentials.find(account => account.username === maker.username);
      const checkerCredential = credentials.find(account => account.username === checker.username);
      if (!makerCredential?.password || !checkerCredential?.password) throw new Error('trial_role_credentials_missing');
      const makerApi = await apiSession(config.origin, makerCredential);
      const checkerApi = await apiSession(config.origin, checkerCredential);
      const receipts = [];
      for (const manifest of manifests) receipts.push(await publishTemplateApi(pool, makerApi, checkerApi, manifest));
      await makerApi('/api/auth/logout', {});
      await checkerApi('/api/auth/logout', {});
      return { ...preflight, transport: 'native_http_api', receipts };
    }
    const service = new ReviewConfigService(pool, new LocalOpaExecutor(env.P3_OPA_BINARY));
    const receipts = [];
    for (const manifest of manifests) receipts.push(await publishTemplate(pool, service, maker.actor, checker.actor, manifest));
    return { ...preflight, receipts };
  } finally { await pool.end(); }
}

type NativeApi = (path: string, body?: unknown) => Promise<any>;
async function apiSession(origin: string, credential: { username: string; password: string }): Promise<NativeApi> {
  const cookies = new Map<string, string>();
  let csrf = '';
  const call: NativeApi = async (path, body) => {
    const response = await fetch(`http://127.0.0.1:8022${path}`, {
      method: body === undefined ? 'GET' : 'POST', signal: AbortSignal.timeout(180_000),
      headers: { Origin: origin, Cookie: [...cookies].map(([key, value]) => `${key}=${value}`).join('; '),
        ...(body === undefined ? {} : { 'Content-Type': 'application/json', 'x-csrf-token': csrf }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    for (const raw of response.headers.getSetCookie()) {
      const pair = raw.split(';')[0]!, i = pair.indexOf('=');
      cookies.set(pair.slice(0, i), pair.slice(i + 1));
    }
    const value = await response.json() as any;
    if (!response.ok) throw new AppError(response.status, String(value.error?.code ?? 'native_api_failed'));
    if (typeof value.csrf === 'string') csrf = value.csrf;
    return value;
  };
  await call('/api/auth/session');
  const session = await call('/api/auth/login', { username: credential.username, password: credential.password });
  if (session.user?.username !== credential.username || session.user?.mustChangePassword) throw new Error('trial_role_session_invalid');
  return call;
}

async function publishTemplateApi(pool: pg.Pool, maker: NativeApi, checker: NativeApi, manifest: ReviewConfigManifest) {
  const hash = configHash(manifest), releaseId = manifest.releaseId;
  const rows: ReviewConfigView[] = (await maker('/api/review-configs')).items;
  const matching = rows.filter(value => value.manifest.releaseId === releaseId);
  if (matching.length > 1 || matching.some(value => value.manifestHash !== hash)) throw new Error('existing_rule_draft_conflict');
  let draft: ReviewConfigView = matching[0] ?? await maker('/api/review-configs', { manifest, idempotencyKey: `${releaseId}:create:${hash}` });
  const command = (action: string) => ({ expectedRevision: draft.revision, idempotencyKey: `${releaseId}:${action}:${hash}` });
  const path = `/api/review-configs/${draft.id}`;
  if (draft.status === 'draft') draft = await maker(path + '/validate', command('validate'));
  if (!draft.validation.valid) throw new Error('native_rule_validation_failed');
  if (draft.status === 'validated') draft = await maker(path + '/trial', command('trial'));
  if (!draft.trial?.passed) throw new Error('native_rule_trial_failed');
  if (draft.status === 'trial_passed') draft = await checker(path + '/approve', command('approve'));
  if (draft.status === 'approved') draft = await checker(path + '/publish', command('publish'));
  if (draft.status !== 'published') throw new Error('native_rule_publication_incomplete');
  const readBack: ReviewConfigView = await maker(path);
  const value = await getPublished(pool, releaseId);
  if (readBack.status !== 'published' || readBack.manifestHash !== value.manifestHash) throw new Error('native_rule_readback_mismatch');
  return { releaseId, status: readBack.status, draftId: draft.id, scope: value.manifest.scope,
    fields: value.manifest.fields.length, rules: value.manifest.rules.length,
    fixturesPassed: readBack.trial?.results.filter(result => result.passed).length ?? 0,
    manifestHash: value.manifestHash, packageHash: value.packageHash, trialHash: value.trialHash, approvalHash: value.approvalHash };
}

async function publishTemplate(pool: pg.Pool, service: ReviewConfigService, maker: Actor, checker: Actor, manifest: ReviewConfigManifest) {
  const hash = configHash(manifest), releaseId = manifest.releaseId;
  const published = (await pool.query('SELECT manifest_hash FROM business.review_config_releases WHERE release_id=$1', [releaseId])).rows[0];
  if (published) {
    if (published.manifest_hash !== hash) throw new Error('existing_release_content_mismatch');
    const value = await getPublished(pool, releaseId);
    return { releaseId, status: value.status, reused: true, manifestHash: value.manifestHash, packageHash: value.packageHash, trialHash: value.trialHash, approvalHash: value.approvalHash };
  }
  const drafts = (await pool.query(`SELECT id,manifest_hash,author_person_id FROM business.review_config_drafts
    WHERE manifest->>'releaseId'=$1 ORDER BY created_at`, [releaseId])).rows;
  if (drafts.length > 1 || drafts.some(row => row.manifest_hash !== hash || row.author_person_id !== maker.personId)) throw new Error('existing_rule_draft_conflict');
  let draft: ReviewConfigView = drafts.length ? await service.get(maker, drafts[0].id) :
    await service.create(maker, { manifest, idempotencyKey: `${releaseId}:create:${hash}` });
  const command = (action: string) => ({ expectedRevision: draft.revision, idempotencyKey: `${releaseId}:${action}:${hash}` });
  if (draft.status === 'draft') draft = await service.validate(maker, draft.id, command('validate'));
  if (!draft.validation.valid) throw new Error('native_rule_validation_failed');
  if (draft.status === 'validated') draft = await service.trial(maker, draft.id, command('trial'));
  if (!draft.trial?.passed) throw new Error('native_rule_trial_failed');
  if (draft.status === 'trial_passed') draft = await service.approve(checker, draft.id, command('approve'));
  if (draft.status === 'approved') draft = await service.publish(checker, draft.id, command('publish'));
  if (draft.status !== 'published') throw new Error('native_rule_publication_incomplete');
  const value = await getPublished(pool, releaseId);
  return { releaseId, status: draft.status, draftId: draft.id, scope: value.manifest.scope,
    fields: value.manifest.fields.length, rules: value.manifest.rules.length,
    fixturesPassed: draft.trial?.results.filter(result => result.passed).length ?? 0,
    manifestHash: value.manifestHash, packageHash: value.packageHash, trialHash: value.trialHash, approvalHash: value.approvalHash };
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const args = process.argv.slice(2);
  const allowed = new Set(['--execute', '--api', '--credentials', '--maker', '--checker', '--release-prefix']);
  const options: BootstrapOptions = {};
  for (let i = 0; i < args.length; i++) {
    const arg = args[i]!;
    if (!allowed.has(arg)) throw new Error('invalid_bootstrap_argument');
    if (arg === '--execute') options.execute = true;
    else if (arg === '--api') options.api = true;
    else {
      const value = args[++i];
      if (!value || value.startsWith('--')) throw new Error('missing_bootstrap_argument');
      if (arg === '--maker') options.maker = value;
      if (arg === '--checker') options.checker = value;
      if (arg === '--credentials') options.credentials = value;
      if (arg === '--release-prefix') options.releasePrefix = value;
    }
  }
  try { console.log(JSON.stringify(await bootstrapLightRules(options), null, 2)); }
  catch (error) {
    // Keep credentials, SQL payloads and infrastructure responses out of receipts.
    console.error(JSON.stringify({ error: error instanceof AppError ? error.code : error instanceof Error && /^[a-z_]+$/.test(error.message) ? error.message : 'light_rule_bootstrap_failed' }));
    process.exitCode = 1;
  }
}
