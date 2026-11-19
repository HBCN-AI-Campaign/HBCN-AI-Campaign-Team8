/** One absolute budget and at most one same-session wrap-up. */
export const CHAT_WRAP_UP = '本轮探索已停止。仅使用本session已取得的内容，不调用任何工具或开始新检索。现在整理可展示的阶段结论、实际来源和未完成事项；区分已核实与未核实，无有效内容则明确说明。不要输出思维过程、内部工具堆栈，不宣称未完成工作已完成。'

export function finalizationClock(timeout: number) {
  const reserve = Math.min(60_000, Math.max(100, Math.floor(timeout / 10)))
  let timer: ReturnType<typeof setTimeout>
  const ready = new Promise<void>(resolve => { timer = setTimeout(resolve, Math.max(0, timeout - reserve)) })
  return { ready, clear: () => clearTimeout(timer!) }
}

export async function runWithFinalization<T>(options: {
  work: () => Promise<T>; soft: Promise<void>; hard: Promise<never>;
  stopExploration: () => void; interrupt: () => Promise<unknown>; finalize: () => Promise<T>;
}): Promise<T> {
  const work = options.work()
  const first = await Promise.race([
    work.then(value => ({ done: true as const, value })),
    options.soft.then(() => ({ done: false as const })), options.hard,
  ])
  if (first.done) return first.value
  options.stopExploration()
  await Promise.race([options.interrupt(), options.hard])
  await Promise.race([work.catch(() => undefined), options.hard])
  return Promise.race([options.finalize(), options.hard])
}
