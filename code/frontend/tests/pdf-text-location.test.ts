import { describe, expect, it } from 'vitest'
import type { PageViewport } from 'pdfjs-dist'
import { pdfTextLocation } from '@/components/pdfTextLocation'

const viewport = { width: 600, height: 800,
  convertToViewportRectangle: ([x0, y0, x1, y1]: number[]) => [x0, 800 - y0, x1, 800 - y1],
} as unknown as PageViewport
const item = (str: string) => ({ str, transform: [1, 0, 0, 12, 60, 600], width: 120, height: 12 })

describe('literal original-page text geometry', () => {
  it('refines a payment amount from actual text-item coordinates, tolerating number grouping', () => {
    expect(pdfTextLocation([item('300,000.00')], '300000.00', viewport)).toEqual([.1, .235, .3, .25])
  })
  it('does not pick the first repeated amount, including duplicates inside one text item', () => {
    expect(pdfTextLocation([item('100'), item('100')], '100', viewport)).toBeNull()
    expect(pdfTextLocation([item('USD:100; USD:100'), item('USD:100')], 'USD:100', viewport)).toBeNull()
  })
  it('does not match inside another account, infer missing text, or create boxes for scans', () => {
    expect(pdfTextLocation([item('1205077602')], '205077602', viewport)).toBeNull()
    expect(pdfTextLocation([item('Other name')], 'Borrower', viewport)).toBeNull()
    expect(pdfTextLocation([], '300000.00', viewport)).toBeNull()
  })
})
