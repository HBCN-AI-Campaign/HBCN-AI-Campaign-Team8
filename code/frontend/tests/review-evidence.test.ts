import { describe, expect, it } from 'vitest'
import { reviewDisplayText, reviewEvidenceRows, validReviewLocation } from '../src/views/task-object/reviewEvidence'

describe('persisted review evidence locations', () => {
  it.each([false, true])('shows OCR table text with row and cell separators (escaped=%s), preserving the source', escaped => {
    const html = '<table><tbody><tr><td rowspan="14">Multiple Currency Revolving Loan Facility</td> <td rowspan="14">USD 60,000,000</td></tr><tr><th colspan="2">Borrower A</th><td>1,200,000.00</td></tr></tbody></table>'
    const quote = escaped ? html.replace(/</g, '&lt;').replace(/>/g, '&gt;') : html
    const source = { doc_code: 'FOL', pdf_file: 'uploads/original.pdf', page: 5, bbox: [.1, .2, .4, .5] }
    const ref = { quote, source }
    const before = JSON.stringify(ref)
    const [row] = reviewEvidenceRows([ref])
    expect(row.text).toBe('Multiple Currency Revolving Loan Facility | USD 60,000,000\nBorrower A | 1,200,000.00')
    expect(row.source).toEqual(source)
    expect(validReviewLocation(row.source)).toBe(true)
    expect(JSON.stringify(ref)).toBe(before)
  })

  it('keeps ordinary comparisons and unsupported markup as literal text', () => {
    expect(reviewDisplayText('金额 < 100；期限 > 1')).toBe('金额 < 100；期限 > 1')
    expect(reviewDisplayText('&lt;img src="x"&gt; 100')).toBe('&lt;img src="x"&gt; 100')
    expect(reviewDisplayText('**金额**&lt;br&gt;<strong>100</strong>')).toBe('金额\n100')
  })

  it('accepts flat run45-shaped references and adds only the original document path', () => {
    const ref = { doc_code: 'DI', field_key: 'purpose', value: '合成用途', page: 2, bbox: [.1, .2, .4, .5] }
    const [row] = reviewEvidenceRows([ref], [{ doc_code: 'DI', pdf_file: 'uploads/synthetic.pdf' }])
    expect(row.source).toEqual({ ...ref, pdf_file: 'uploads/synthetic.pdf' })
    expect(validReviewLocation(row.source)).toBe(true)
    expect(ref).not.toHaveProperty('pdf_file')
  })

  it('keeps unavailable coordinates unavailable and rejects malformed boxes', () => {
    for (const bbox of [null, [], [.4, .2, .1, .5], [-.1, .2, .4, .5], [.1, .2, Infinity, .5]]) {
      const [row] = reviewEvidenceRows([{ doc_code: 'DI', value: '合成', page: 1, bbox }],
        [{ doc_code: 'DI', pdf_file: 'uploads/synthetic.pdf' }])
      expect(validReviewLocation(row.source)).toBe(false)
      expect(row.source?.bbox).toEqual(bbox)
    }
    expect(validReviewLocation({ pdf_file: 'x', page: 0, bbox: [.1, .2, .4, .5] })).toBe(false)
  })

  it('preserves legacy nested sources and never guesses an ambiguous document', () => {
    const source = { doc_code: 'IV', pdf_file: 'uploads/old.pdf', page: 1, bbox: [.1, .2, .4, .5] }
    expect(reviewEvidenceRows([['金额', '100', '', source]])[0].source).toEqual(source)
    expect(reviewEvidenceRows([{ text: '引用', source }])[0].source).toEqual(source)
    const [row] = reviewEvidenceRows([{ doc_code: 'DI', page: 1, bbox: [.1, .2, .4, .5] }],
      [{ doc_code: 'DI', pdf_file: 'a' }, { doc_code: 'DI', pdf_file: 'b' }])
    expect(row.source?.pdf_file).toBeUndefined()
    expect(validReviewLocation(row.source)).toBe(false)
  })
})
