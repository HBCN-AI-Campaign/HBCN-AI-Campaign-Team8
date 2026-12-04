import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,mkdirSync,readFileSync,readdirSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {gunzipSync} from 'node:zlib';
import {PRECOMPRESS_MIN_BYTES,gzipDeterministic,precompressDirectory} from '../scripts/web-precompress.mjs';

test('gzip output is byte-identical for the same input and carries no time or host marker',()=>{
  const source=Buffer.from('export const label="synthetic";\n'.repeat(400));
  const first=gzipDeterministic(source),second=gzipDeterministic(Buffer.from(source));
  assert.deepEqual(first,second);
  assert.deepEqual([...first.subarray(0,4)],[0x1f,0x8b,8,0],'gzip magic, deflate, no file name or comment');
  assert.equal(first.readUInt32LE(4),0,'MTIME is zero');
  assert.equal(first[9],255,'OS byte is "unknown" on every build host');
  assert.deepEqual(gunzipSync(first),source);
});

test('only text assets above the threshold get a .gz sibling; originals stay for clients without gzip',t=>{
  const directory=mkdtempSync(join(tmpdir(),'web-precompress-'));t.after(()=>rmSync(directory,{recursive:true,force:true}));
  const large='body{color:#db0011}\n'.repeat(200),script='export default 1;\n'.repeat(200);
  writeFileSync(join(directory,'cases-a1.css'),large);writeFileSync(join(directory,'auth-b2.js'),script);
  writeFileSync(join(directory,'tiny-c3.js'),'x'.repeat(PRECOMPRESS_MIN_BYTES-1));
  writeFileSync(join(directory,'logo-d4.png'),Buffer.alloc(4096,7));
  mkdirSync(join(directory,'nested.js'));
  const written=precompressDirectory(directory);
  assert.deepEqual(written.map(entry=>entry.name),['auth-b2.js','cases-a1.css']);
  assert(written.every(entry=>entry.gzipBytes<entry.bytes));
  assert.deepEqual(readdirSync(directory).sort(),['auth-b2.js','auth-b2.js.gz','cases-a1.css','cases-a1.css.gz','logo-d4.png','nested.js','tiny-c3.js']);
  assert.equal(gunzipSync(readFileSync(join(directory,'cases-a1.css.gz'))).toString(),large);
  const before=readFileSync(join(directory,'auth-b2.js.gz'));
  // A repeated run over the same build output rewrites the same bytes and never compresses a .gz again.
  assert.deepEqual(precompressDirectory(directory).map(entry=>entry.name),['auth-b2.js','cases-a1.css']);
  assert.deepEqual(readFileSync(join(directory,'auth-b2.js.gz')),before);
});
