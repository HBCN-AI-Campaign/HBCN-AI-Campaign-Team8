import assert from 'node:assert/strict';
import test from 'node:test';
import {createHash} from 'node:crypto';
import {createCanvas} from '@napi-rs/canvas';
import {mapSourceLayout,reusableSource,type ReusableSourcePage} from '../packages/server/src/modules/documents/light-source-reuse.js';

const digest=(value:Uint8Array|string)=>createHash('sha256').update(value).digest('hex');
const original=Buffer.from('isolated contract source bytes');
const png=createCanvas(100,200).toBuffer('image/png');
const fixture:ReusableSourcePage={hit:true,schema:'light-source-page/1',source_sha256:digest(original),
  source_version:'normalized-ocr-pages/1:textin:source-v1',cache_sha256:'b'.repeat(64),provider:'textin',page_count:1,
  original_images_verified:true,image_sha256:digest(png),image_base64:png.toString('base64'),
  page:{number:1,width:100,height:200,blocks:[{id:'p1b1',text:'Borrower: literal source',bbox:[.1,.2,.8,.3],method:'textin_sdk',score:null}]}};

test('maps literal source and real normalized geometry, without business values',()=>{
  const result=mapSourceLayout(fixture,200,400);
  const raw=result.pages[0]!.result as any;
  assert.equal(raw.parsing_res_list[0].block_content,'Borrower: literal source');
  assert.deepEqual(raw.parsing_res_list[0].block_bbox,[20,80,160,120]);
  assert.equal(raw.model_settings.source_provider,'textin');
  assert.equal('fields' in raw,false);
  assert.throws(()=>mapSourceLayout(fixture,300,100),/aspect/);
});

test('checks original, page version and returned image before source reuse',async()=>{
  const previous=globalThis.fetch;
  try{
    globalThis.fetch=async()=>new Response(JSON.stringify(fixture),{headers:{'Content-Type':'application/json'}});
    const env={LIGHT_SOURCE_REUSE_URL:'http://127.0.0.1:8020/api/internal/light-source/reuse',LIGHT_SOURCE_REUSE_TOKEN:'test-local'};
    const source=await reusableSource(original,1,new AbortController().signal,env);
    assert(source);assert.equal(source.used,false);
    await source.ocr.parse(png,{returnWordBox:true});assert.equal(source.used,true);
    await assert.rejects(reusableSource(Buffer.from('other original'),1,new AbortController().signal,env),/integrity/);
    await assert.rejects(reusableSource(original,2,new AbortController().signal,env),/integrity/);
  }finally{globalThis.fetch=previous;}
});

test('cache miss leaves the native parser responsible for fields',async()=>{
  const previous=globalThis.fetch;
  try{
    globalThis.fetch=async()=>new Response(JSON.stringify({hit:false}));
    assert.equal(await reusableSource(original,1,new AbortController().signal,{LIGHT_SOURCE_REUSE_URL:'http://localhost/reuse',LIGHT_SOURCE_REUSE_TOKEN:'local'}),undefined);
  }finally{globalThis.fetch=previous;}
});

test('strict verification stops at incomplete source or cache miss before OCR fallback',async()=>{
  const previous=globalThis.fetch;
  const env={LIGHT_SOURCE_REUSE_URL:'http://localhost/reuse',LIGHT_SOURCE_REUSE_TOKEN:'local',LIGHT_SOURCE_REUSE_REQUIRED:'true'};
  try{
    globalThis.fetch=async()=>new Response(JSON.stringify({...fixture,complete_source:false,geometry_level:'block_only',raw_receipts_available:false}));
    await assert.rejects(reusableSource(original,1,new AbortController().signal,env),/source_reuse_incomplete/);
    globalThis.fetch=async()=>new Response(JSON.stringify({hit:false}));
    await assert.rejects(reusableSource(original,1,new AbortController().signal,env),/source_reuse_missing/);
  }finally{globalThis.fetch=previous;}
});

test('verified native PDF source needs no invented OCR receipt',async()=>{
  const previous=globalThis.fetch;
  try{
    globalThis.fetch=async()=>new Response(JSON.stringify({...fixture,provider:'native_pdf',source_version:'native-pdf-source/1',
      original_images_verified:false,source_integrity_verified:true,raw_receipts_status:'not_applicable',complete_source:true,geometry_level:'source_geometry'}));
    const result=await reusableSource(original,1,new AbortController().signal,{
      LIGHT_SOURCE_REUSE_URL:'http://localhost/reuse',LIGHT_SOURCE_REUSE_TOKEN:'local',LIGHT_SOURCE_REUSE_REQUIRED:'true'});
    assert(result);assert.equal(result.source.provider,'native_pdf');assert.equal(result.used,false);
  }finally{globalThis.fetch=previous;}
});
