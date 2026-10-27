import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import OcrPdfPage, { mapOcrBoxToPercent } from '../src/OcrPdfPage'
import type { QualityPage } from '../src/api'

const { getDocument } = vi.hoisted(() => ({ getDocument: vi.fn() }))
vi.mock('pdfjs-dist', () => ({ GlobalWorkerOptions: { workerSrc: '' }, getDocument }))

class TestResizeObserver {
  constructor(private callback: ResizeObserverCallback) {}
  observe(target: Element) { this.callback([{ target, contentRect: { width: 640 } } as ResizeObserverEntry], this as unknown as ResizeObserver) }
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', TestResizeObserver)
  getDocument.mockReturnValue({ promise: new Promise(() => {}), destroy: vi.fn() })
})
afterEach(() => vi.unstubAllGlobals())

describe('OCR image-pixel coordinates', () => {
  it('normalizes a valid box against the exact submitted image dimensions', () => {
    expect(mapOcrBoxToPercent([150, 75, 450, 225], 600, 300)).toEqual({
      left: '25%', top: '25%', width: '50%', height: '50%',
    })
  })

  it.each([
    [null, 600, 300],
    [[1, 2, 3, 4], 0, 300],
    [[-1, 2, 3, 4], 600, 300],
    [[1, 2, 601, 4], 600, 300],
    [[4, 2, 3, 4], 600, 300],
    [[1, 2, Number.NaN, 4], 600, 300],
  ])('refuses invalid or unbounded coordinates: %j', (box, width, height) => {
    expect(mapOcrBoxToPercent(box, width, height)).toBeNull()
  })

  it('does not draw OCR boxes when an older record has no submitted-image dimensions', () => {
    const page: QualityPage = { page: 1, text: '金额 5000 USD', extraction: {
      method: 'hsbc_cloud_paddle_ocr', ocr_coordinate_space: 'submitted_image_pixels',
      ocr_blocks: [{ text: '5000 USD', box: [80, 100, 180, 130] }],
    } }
    const view = render(<OcrPdfPage sourceUrl="/api/v1/documents/11111111-1111-1111-1111-111111111111/source" page={page} />)

    expect(screen.getByText(/没有保存坐标对应的提交图像尺寸/)).toBeTruthy()
    expect(view.container.querySelector('.ocr-hitbox')).toBeNull()
  })
})
