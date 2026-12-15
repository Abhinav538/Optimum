import { describe, expect, it } from 'vitest'

import type { FormulationSource } from '../../api/types'
import { describeSource, sourceLabel } from './source'

const live: FormulationSource = {
  kind: 'live',
  model: 'claude-opus-5-5',
  attempts: 2,
  elapsed_ms: 12_400,
  recorded_at: null,
  usage: { input_tokens: 5200, output_tokens: 2310 },
  example_id: null,
}

describe('formulation source', () => {
  it('describes a live formulation from the numbers the server reported', () => {
    expect(sourceLabel(live)).toBe('AI')
    // The model id the server reports is not shown.
    expect(describeSource(live)).toBe(
      'Formulated by the AI in 12.40 s · 2 attempts · 2,310 output tokens',
    )
  })

  it('says when an answer was replayed from a recording', () => {
    const recorded: FormulationSource = {
      ...live,
      kind: 'recorded',
      attempts: 1,
      recorded_at: '2026-12-11T09:30:00Z',
      example_id: 'product_mix',
    }
    expect(sourceLabel(recorded)).toBe('AI · recorded')
    expect(describeSource(recorded)).toMatch(
      /1 attempt · .* · recorded 2026-12-11, replayed without an API call$/,
    )
  })

  it('marks the reference model as not coming from the AI', () => {
    const gold: FormulationSource = {
      kind: 'gold',
      model: null,
      attempts: 0,
      elapsed_ms: null,
      recorded_at: null,
      usage: {},
      example_id: 'product_mix',
    }
    expect(sourceLabel(gold)).toBe('Reference model')
    expect(describeSource(gold)).toMatch(/no API call/)
  })
})
