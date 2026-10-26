import { describe, expect, it } from 'vitest'
import { reviewEvidenceRows, validReviewLocation } from '../src/views/task-object/reviewEvidence'

describe('persisted review evidence locations', () => {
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
