import test from 'node:test';
import assert from 'node:assert/strict';
import {isPageLoadError} from '../apps/web/src/page-load-error.ts';

test('page recovery recognizes Chrome, Firefox, Safari and Vite asset failures', () => {
  for (const message of [
    'Failed to fetch dynamically imported module: https://example.test/assets/rules-old.js',
    'error loading dynamically imported module: https://example.test/assets/rules-old.js',
    'Importing a module script failed.',
    'Unable to preload CSS for /assets/rules-old.css',
    'Loading chunk 2 failed.',
    'Loading CSS chunk 2 failed.',
  ]) assert.equal(isPageLoadError(new TypeError(message)), true, message);
});

test('ordinary render, API, permission and non-Error failures are not described as stale assets', () => {
  for (const error of [new TypeError('Cannot read properties of undefined'), new TypeError('Failed to fetch'),
    new Error('permission_denied'), null, undefined, 'private detail', {message: 'Failed to fetch dynamically imported module'}]) {
    assert.equal(isPageLoadError(error), false);
  }
});
