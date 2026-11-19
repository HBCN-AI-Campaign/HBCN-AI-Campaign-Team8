import { test } from 'node:test'
import assert from 'node:assert/strict'
import ts from 'typescript'
import { readFile } from 'node:fs/promises'
const source = ts.transpileModule(await readFile(new URL('./chat-finalization.ts', import.meta.url), 'utf8'), { compilerOptions: { module: ts.ModuleKind.ES2022 } }).outputText
const { runWithFinalization, finalizationClock } = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`)
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => { resolve=a; reject=b }); return {promise,resolve,reject} }
test('early completion never starts wrap-up', async () => {
  let calls=0
  assert.equal(await runWithFinalization({work:async()=> 'done',soft:deferred().promise,hard:deferred().promise,stopExploration:()=>calls++,interrupt:async()=>calls++,finalize:async()=>{calls++;return 'wrap'}}),'done')
  assert.equal(calls,0)
})
test('soft deadline interrupts old work then wraps exactly once in order', async () => {
  const work=deferred(),soft=deferred();const order=[]
  const result=runWithFinalization({work:()=>work.promise,soft:soft.promise,hard:deferred().promise,stopExploration:()=>order.push('block-tools'),interrupt:async()=>{order.push('interrupt');work.reject(new Error('interrupted'))},finalize:async()=>{order.push('same-session-wrap');return 'partial'}})
  soft.resolve();assert.equal(await result,'partial');assert.deepEqual(order,['block-tools','interrupt','same-session-wrap'])
})
test('hard timeout bounds a hung interrupt without starting a second prompt', async () => {
  const soft=deferred(),hard=deferred();let wrap=0
  const result=runWithFinalization({work:()=>deferred().promise,soft:soft.promise,hard:hard.promise,stopExploration:()=>{},interrupt:()=>deferred().promise,finalize:async()=>wrap++})
  soft.resolve();await Promise.resolve();hard.reject(new Error('hard'));await assert.rejects(result,/hard/);assert.equal(wrap,0)
})
test('user cancellation before reserve never starts finalization', async () => {
  const hard=deferred();let wrap=0
  const result=runWithFinalization({work:()=>deferred().promise,soft:deferred().promise,hard:hard.promise,stopExploration:()=>{},interrupt:async()=>{},finalize:async()=>wrap++})
  hard.reject(new Error('cancelled'));await assert.rejects(result,/cancelled/);assert.equal(wrap,0)
})
test('reserve uses original absolute budget and clears early', async () => {
  const set=globalThis.setTimeout,clear=globalThis.clearTimeout;let delay,cleared=false
  globalThis.setTimeout=(fn,ms)=>{delay=ms;return 1};globalThis.clearTimeout=()=>{cleared=true}
  try { const clock=finalizationClock(1000);assert.equal(delay,900);clock.clear();assert.ok(cleared);finalizationClock(3600000);assert.equal(delay,3540000) }
  finally {globalThis.setTimeout=set;globalThis.clearTimeout=clear}
})
