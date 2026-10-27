import { expect, it } from 'vitest'
import { qualityReason } from '../src/QualityReview'

it('explains omitted Office regions and cached formulas without claiming completeness', () => {
  expect(qualityReason('spreadsheet_objects_not_transcribed')).toContain('图片、图表或嵌入对象未转录')
  expect(qualityReason('formula_cached_values_unverified')).toContain('尚未核验是否最新')
  expect(qualityReason('textboxes_not_transcribed')).toContain('文本框')
  expect(qualityReason('drawing_objects_not_transcribed')).toContain('不一定是图片')
  expect(qualityReason('tracked_changes_unresolved')).toContain('修订')
  expect(qualityReason('notes_not_transcribed')).toContain('脚注或尾注')
  expect(qualityReason('html_complex_table_structure')).toContain('合并单元格或嵌套表')
  expect(qualityReason('html_complex_table_structure')).toContain('金额对应关系')
  expect(qualityReason('unknown_future_risk')).toBe('解析风险：unknown_future_risk')
})
