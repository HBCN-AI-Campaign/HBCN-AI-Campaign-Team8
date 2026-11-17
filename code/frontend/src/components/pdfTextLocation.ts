import type { PageViewport } from 'pdfjs-dist'

type TextItem = { str: string; transform: number[]; width: number; height: number }
const compact = (value: string) => value.normalize('NFKC').replace(/[\s,]+/g, '').toLowerCase()

/** Only a unique literal match on the requested PDF page can refine a locator. */
export function pdfTextLocation(items: unknown[], quote: string, viewport: PageViewport): number[] | null {
  const needle = compact(quote)
  if (!needle) return null
  const matches: TextItem[] = []
  for (const item of items) {
    const text = item as Partial<TextItem>
    if (typeof text.str !== 'string' || !Array.isArray(text.transform)
      || text.transform.length !== 6 || !text.transform.every(Number.isFinite)
      || !Number.isFinite(text.width) || !Number.isFinite(text.height)) continue
    const haystack = compact(text.str)
    let at = haystack.indexOf(needle)
    while (at >= 0) {
      // Count occurrences, not just matching items: repeated text is ambiguous.
      if (!/[\p{L}\p{N}]/u.test(haystack[at - 1] ?? '')
        && !/[\p{L}\p{N}]/u.test(haystack[at + needle.length] ?? '')) {
        matches.push(item as TextItem)
        if (matches.length > 1) return null
      }
      at = haystack.indexOf(needle, at + 1)
    }
  }
  if (matches.length !== 1) return null
  const item = matches[0]
  const [x, y] = [item.transform[4], item.transform[5]]
  const rect = viewport.convertToViewportRectangle([x, y, x + item.width, y + item.height])
  const box = [Math.max(0, Math.min(rect[0], rect[2]) / viewport.width),
    Math.max(0, Math.min(rect[1], rect[3]) / viewport.height),
    Math.min(1, Math.max(rect[0], rect[2]) / viewport.width),
    Math.min(1, Math.max(rect[1], rect[3]) / viewport.height)]
  return box.every(Number.isFinite) && box[2] > box[0] && box[3] > box[1] ? box : null
}
