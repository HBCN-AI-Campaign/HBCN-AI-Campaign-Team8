import { describe, expect, it } from 'vitest'
import { findingNeedsAction, summarizeReview } from '../src/views/task-object/reviewSnapshot'
import { syntheticFinding } from './fixtures/synthetic-review'

describe('current pass/NA requiring renewal of an earlier disposition', () => {
  it.each(['pass', 'not_applicable'] as const)('%s remains pending until the current disposition is recorded', status => {
    const current = { ...syntheticFinding(status), requires_resolution: true,
      resolution_review_required: true, previous_resolution: { reason: 'old conclusion only' } }
    expect(findingNeedsAction(current)).toBe(true)
    expect(summarizeReview([current], true, true).pending).toBe(1)
    expect(summarizeReview([current], true, true).hint.message).toContain('待处置')
  })

  it.each(['pass', 'not_applicable'] as const)('%s does not create a new requirement for ordinary or already renewed results', status => {
    const ordinary = { ...syntheticFinding(status), requires_resolution: true }
    expect(findingNeedsAction(ordinary)).toBe(false)
    const renewed = { ...ordinary, resolution_review_required: false,
      resolution: { action: 'acknowledge' as const, reason: 'current checked', actor_id: 1,
        actor_name: 'synthetic', recorded_at: 'synthetic' } }
    expect(findingNeedsAction(renewed)).toBe(false)
  })

  it.each(['pass', 'not_applicable'] as const)('%s keeps disposition requirements and existing acknowledgements authoritative', status => {
    const noRequirement = { ...syntheticFinding(status), requires_resolution: false,
      resolution_review_required: true }
    expect(findingNeedsAction(noRequirement)).toBe(false)
    const alreadyAcknowledged = { ...noRequirement, requires_resolution: true,
      resolution: { action: 'acknowledge' as const, reason: 'already checked', actor_id: 1,
        actor_name: 'synthetic', recorded_at: 'synthetic' } }
    expect(findingNeedsAction(alreadyAcknowledged)).toBe(false)
  })
})
