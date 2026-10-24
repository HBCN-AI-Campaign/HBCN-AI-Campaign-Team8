import { describe, expect, it } from 'vitest'
import { reviewDecisionHint } from '@/utils'

describe('review decision hint', () => {
  it('never offers approval while business review items are unresolved', () => {
    expect(reviewDecisionHint({ pass: 0, fail: 0, warn: 11 }, 41)).toEqual({
      type: 'error',
      message: '仍有 41 项未决（解析质量、必填字段与专项检查），未核验前不能归档',
    })
  })

  it('reports hard rule failures before unresolved items', () => {
    expect(reviewDecisionHint({ pass: 0, fail: 2, warn: 3 }, 41)).toEqual({
      type: 'error',
      message: '存在 2 项不通过，建议退回要求补件',
    })
  })

  it('offers approval only when nothing is unresolved', () => {
    expect(reviewDecisionHint({ pass: 9, fail: 0, warn: 0 }, 0)).toEqual({
      type: 'success',
      message: '未发现不通过项，可审核通过',
    })
  })
})