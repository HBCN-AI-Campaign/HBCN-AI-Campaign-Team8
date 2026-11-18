/** Existing rule DTO delivered through the SDK's validated tool arguments. */
export const BUSINESS_RESULT_TOOL = 'submit_business_review_result'

const status = { type: 'string', enum: ['pass', 'fail', 'needs_review', 'not_applicable'] } as const
const references = { type: 'array', items: { anyOf: [{ type: 'object' }, { type: 'string' }] } } as const

export const businessResultSchema = {
  type: 'object',
  properties: {
    items: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          status,
          reason: { type: 'string', description: '简短中文：关键事实与结论依据。完整引文放 evidence_refs。' },
          reminder: {
            anyOf: [{ type: 'string' }, { type: 'array', items: { type: 'string' } }],
            description: '一句可执行的下一步；无额外事项时留空。',
          },
          confidence: { type: ['number', 'null'], minimum: 0, maximum: 1 },
          evidence_refs: references,
          review_issue: {
            type: ['string', 'null'], enum: ['missing_evidence', 'complex_reasoning', null],
            description: '仅 needs_review 时标明原因：缺材料/依据用 missing_evidence；已有必要事实但复杂语义推理未解决用 complex_reasoning；其余留空。',
          },
          summary_issue_key: {
            type: ['string', 'null'],
            description: '可选：仅单一缺证根因的needs_review使用；同一缺件/字段/基准及同一文档和支付范围才共享键。独立矛盾或多根因留空。',
          },
          summary_issue_reason: {
            type: ['string', 'null'], description: '可选：一句中文说明该共同缺口，逐规则结论与风险仍分别保留。',
          },
          risk_level: { type: ['string', 'null'], enum: ['high', 'medium', 'low', null] },
          risk_reason: { type: ['string', 'null'] },
          related_fields: { type: 'array', items: { type: 'object', properties: {
            doc_id: { type: 'integer' }, field_key: { type: 'string' },
          }, required: ['doc_id', 'field_key'] } },
          subrule_results: {
            type: 'array',
            description: '按本轮 source_definition.sub_rules 返回每个子项，包括仅一个子项的编号规则；保留原 seq，不按数组位置重新编号。无子规则时可省略。',
            items: {
              type: 'object',
              properties: {
                seq: { type: 'integer', description: '本轮执行定义中的原始子规则序号。' },
                status,
                reason: { type: 'string', minLength: 1, description: '本子项的适用性、关键证据或具体缺口，不用分组结论替代。' },
                evidence_refs: references,
              },
              required: ['seq', 'status', 'reason', 'evidence_refs'],
            },
          },
        },
        required: ['id', 'status', 'reason'],
      },
    },
  },
  required: ['items'],
} as const
