import test from 'node:test';
import assert from 'node:assert/strict';
import {isLocalUploadTicket} from '../apps/web/src/upload-host.ts';

test('only the local upload endpoint may be mapped through the portal', () => {
  for (const port of [8022,18332]) assert.equal(isLocalUploadTicket(new URL(`http://127.0.0.1:${port}/api/local-object-upload`)), true);
  for (const url of ['http://example.com:18332/api/local-object-upload', 'https://127.0.0.1:18332/api/local-object-upload', 'http://user@127.0.0.1:18332/api/local-object-upload', 'http://127.0.0.1:18332/api/local-object-upload?x=1', 'http://127.0.0.1:18332/api/other']) assert.equal(isLocalUploadTicket(new URL(url)), false);
});
