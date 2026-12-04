import test from 'node:test';
import assert from 'node:assert/strict';
import {draftHasUnsavedValues, draftNeedsLeaveProtection} from '../apps/web/src/features/intake/draft-unsaved.ts';

test('new form stops being unsaved when either guarantee type is restored to empty', () => {
  for (const type of ['personal_guarantee', 'corporate_guarantee']) {
    const touched = new Set<string>();
    let selection = [type]; touched.add('guaranteeTypes');
    assert.equal(draftHasUnsavedValues(selection.length !== 0, false, touched.size), true);
    selection = [];
    assert.equal(draftHasUnsavedValues(selection.length !== 0, false, touched.size), false);
    assert.equal(touched.has('guaranteeTypes'), true, 'merge intent must remain intact');
  }
});

test('real changes and saved-draft override intent retain protection', () => {
  assert.equal(draftHasUnsavedValues(true, false, 0), true);
  assert.equal(draftHasUnsavedValues(false, true, 1), true);
  assert.equal(draftHasUnsavedValues(false, true, 0), false);
});

test('restored values do not release in-flight attachments or commands', () => {
  assert.equal(draftNeedsLeaveProtection(false, false, 0, false, false, false), false);
  assert.equal(draftNeedsLeaveProtection(true, false, 0, false, false, false), true);
  assert.equal(draftNeedsLeaveProtection(false, true, 0, false, false, false), true);
  assert.equal(draftNeedsLeaveProtection(false, false, 1, false, false, false), true);
  assert.equal(draftNeedsLeaveProtection(false, false, 0, true, false, false), true);
  assert.equal(draftNeedsLeaveProtection(false, false, 0, false, true, false), true);
  assert.equal(draftNeedsLeaveProtection(false, false, 0, false, false, true), true);
});
