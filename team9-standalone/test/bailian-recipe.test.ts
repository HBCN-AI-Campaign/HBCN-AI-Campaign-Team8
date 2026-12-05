import test from 'node:test';
import assert from 'node:assert/strict';
import {createCorporateGuaranteeManifest} from '../packages/contracts/src/corporate-requirements.ts';
import {isSupportedReviewRecipe} from '../packages/contracts/src/review-config.ts';
import {validateReviewConfig} from '../packages/server/src/modules/review/configuration.ts';

test('synthetic PDF recipe pins actual Bailian model without changing the old release',()=>{
 const original=createCorporateGuaranteeManifest('original');
 const next=structuredClone(original); next.releaseId='bailian_synthetic_corporate';
 for(const f of next.fields) if(f.recipe.mode==='cloud_grounded_extract') f.recipe.model='qwen3.8-flash';
 assert.equal(validateReviewConfig(next).valid,true);
 const recipe=next.fields.find(f=>f.recipe.mode==='cloud_grounded_extract')!.recipe;
 assert.equal(isSupportedReviewRecipe(recipe,'synthetic'),true);
 assert.equal(isSupportedReviewRecipe(recipe,'bank'),false);
 assert.equal(isSupportedReviewRecipe({...recipe,model:'other'},'synthetic'),false);
 assert.equal(isSupportedReviewRecipe({...recipe,promptSha256:'0'.repeat(64)},'synthetic'),false);
 assert.equal(original.fields.find(f=>f.recipe.mode==='cloud_grounded_extract')!.recipe.model,'gpt-6-astra');
});
