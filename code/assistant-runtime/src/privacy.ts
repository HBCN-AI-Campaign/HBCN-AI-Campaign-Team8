/** Private-side mapping. This object is never included in a model prompt. */
export type PrivacyState = { scope: string; values: Record<string, string> }

export function parsePrivacy(value: unknown): PrivacyState | undefined {
  if (value === undefined) return undefined
  if (!value || typeof value !== 'object') throw new Error('Invalid privacy projection')
  const item = value as PrivacyState
  if (typeof item.scope !== 'string' || !item.values || typeof item.values !== 'object'
      || Object.entries(item.values).some(([raw, alias]) => !raw || typeof alias !== 'string' || !alias.startsWith('⟦')))
    throw new Error('Invalid privacy projection')
  return { scope: item.scope, values: { ...item.values } }
}

export function projectPrivate<T>(state: PrivacyState | undefined, value: T): T {
  if (!state) return value
  const pairs = Object.entries(state.values).sort((a, b) => b[0].length - a[0].length)
  const mapping = new Map(pairs)
  const pattern = new RegExp(pairs.length ? pairs.map(([raw]) => raw.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') : '(?!)', 'gu')
  const walk = (item: unknown): unknown => {
    if (typeof item === 'string') {
      // Tool content often wraps evidence objects in JSON; inspect that envelope too.
      if (/^\s*[\[{]/u.test(item)) {
        try { return JSON.stringify(walk(JSON.parse(item))) } catch { /* ordinary source text */ }
      }
      return item.replace(/data:image\/[^;]+;base64,[A-Za-z0-9+/=]+/g, '[脱敏模式未发送原始图像]')
        .replace(pattern, part => mapping.get(part)!)
    }
    if (Array.isArray(item)) return item.map(walk)
    if (item && typeof item === 'object') {
      const record = item as Record<string, unknown>
      if (record.type === 'image' || record.type === 'image_url' || String(record.mimeType ?? record.mime_type ?? '').startsWith('image/'))
        return { type: 'text', text: '脱敏模式未向外部模型发送未处理的原始图像；请依据已脱敏文字或由人工查看本地原件。' }
      return Object.fromEntries(Object.entries(item).map(([key, child]) => [key, walk(child)]))
    }
    return item
  }
  return walk(value) as T
}
