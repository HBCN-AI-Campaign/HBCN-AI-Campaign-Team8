import assert from 'node:assert/strict';
import test from 'node:test';
import {createCorporateGuaranteeManifest} from '@hsbc/contracts/corporate-requirements';
import {isCaseConfigurationEnabled} from '@hsbc/contracts/draft';
import {createMixedGuaranteeManifest, GUARANTEE_LABELS} from '@hsbc/contracts/mixed-guarantee';
import {createPersonalGuaranteeManifest} from '@hsbc/contracts/personal-requirements';
import {GuaranteeTypeSchema} from '@hsbc/contracts/review-config';
import {validateReviewConfig} from '@hsbc/server/modules/review/configuration';

const corporate = 'corporate_guarantee';
const personal = 'personal_guarantee';
const templates = [
  {name: 'corporate', create: createCorporateGuaranteeManifest, types: [corporate]},
  {name: 'personal', create: createPersonalGuaranteeManifest, types: [personal]},
  {name: 'mixed', create: createMixedGuaranteeManifest, types: [corporate, personal]},
];

for (const {name, create, types} of templates) {
  test(`the ${name} template validates and binds to the published guarantee scope`, () => {
    const manifest = create('public_scope_test');
    assert.deepEqual(manifest.guaranteeTypes, types);
    assert.equal(isCaseConfigurationEnabled(types), true);
    assert.deepEqual(Object.keys(GUARANTEE_LABELS).sort(), [corporate, personal]);
    assert.deepEqual([...GuaranteeTypeSchema.options].sort(), [corporate, personal]);
    assert(manifest.sources.every(source => GuaranteeTypeSchema.safeParse(source.guaranteeType).success));
    assert(manifest.fields.length > 0 && manifest.rules.length > 0);
    assert.deepEqual(validateReviewConfig(manifest), {valid: true, issues: []});
  });
}
