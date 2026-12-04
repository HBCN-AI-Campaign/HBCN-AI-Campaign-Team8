import assert from 'node:assert/strict';
import test from 'node:test';
import type {SupplementJob, SupplementState} from '../packages/contracts/src/case-supplement.ts';
import type {CaseAssistTurnView} from '../packages/contracts/src/case-assistant.ts';
import {conversationEntries, supplementRequestHint} from '../apps/web/src/features/case-assistant/supplement-conversation.ts';

const state: SupplementState = {available: true, canRequest: true, items: [], documents: [
  {id: 'supplement', filename: '授权书.pdf', supplemental: true, available: true},
  {id: 'standard', filename: '保证书.pdf', supplemental: false, available: true},
  {id: 'unreadable', filename: '待解析.pdf', supplemental: true, available: false},
]};
test('supplement chat retains permission, classification and source availability restrictions', () => {
  assert.equal(supplementRequestHint(state, ['supplement', 'standard']), undefined);
  assert.match(supplementRequestHint(state, [])!, /至少一份/);
  assert.match(supplementRequestHint(state, ['standard'])!, /至少一份/);
  assert.match(supplementRequestHint(state, ['supplement', 'removed'])!, /已变化/);
  assert.match(supplementRequestHint(state, ['unreadable'])!, /已变化/);
  assert.match(supplementRequestHint(state, ['supplement', 'supplement'])!, /已变化/);
  assert.match(supplementRequestHint({...state, canRequest: false}, ['supplement'])!, /权限/);
  assert.match(supplementRequestHint({...state, available: false}, ['supplement'])!, /暂不可用/);
  assert.match(supplementRequestHint({...state, documents: [state.documents[1]!]}, ['standard'])!, /确认/);
  assert.match(supplementRequestHint(undefined, ['supplement'])!, /正在读取/);
});
test('the shared composer still caps the explicit file scope at six', () => {
  const documents = Array.from({length: 7}, (_, i) => ({...state.documents[0]!, id: String(i)}));
  assert.equal(supplementRequestHint({...state, documents}, documents.slice(0, 6).map(d => d.id)), undefined);
  assert.match(supplementRequestHint({...state, documents}, documents.map(d => d.id))!, /六份/);
});
test('chat and newest-first supplement history form one chronological transcript without mutating receipts', () => {
  const turn = (id: string, createdAt: string): CaseAssistTurnView => ({id, createdAt, clientTurnId: id, mode: 'chat', text: id, state: 'ready', caseRevision: 1, roundId: null, roundNumber: 1, reply: null, errorCode: null});
  const job = (id: string, createdAt: string): SupplementJob => ({id, createdAt, request: id, documentIds: ['supplement'], state: 'unknown', validity: 'stale', errorCode: null, output: null, evidence: [], simulated: false});
  const turns = [turn('same-id', '2026-11-17T01:00:00Z'), turn('last', '2026-11-17T04:00:00Z')];
  const jobs = [job('newer', '2026-11-17T03:00:00Z'), job('same-id', '2026-11-17T02:00:00Z')];
  const before = JSON.stringify({turns, jobs});
  const entries = conversationEntries(turns, jobs);
  assert.deepEqual(entries.map(entry => [entry.kind, entry.id]), [['chat', 'same-id'], ['supplement', 'same-id'], ['supplement', 'newer'], ['chat', 'last']]);
  assert.equal(entries[1]?.kind === 'supplement' && entries[1].job, jobs[1]);
  assert.equal(JSON.stringify({turns, jobs}), before);
  assert.deepEqual(conversationEntries([], []), []);
});
