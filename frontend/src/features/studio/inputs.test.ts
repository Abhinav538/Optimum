import { describe, expect, it } from 'vitest'

import type { ModelIR, NeededInput } from '../../api/types'
import { applyInputs, inputKey, parseInput } from './inputs'

const ask = (param: string, key: string[] = []): NeededInput => ({
  param,
  key,
  label: param,
  unit: null,
  question: `What is ${param}?`,
  flagged: true,
})

const model: ModelIR = {
  name: 'Shipping',
  sets: [{ name: 'Cities', label: 'Cities', elements: ['Chicago', 'Denver'] }],
  parameters: [
    { name: 'budget', label: 'Budget', value: null },
    {
      name: 'demand',
      label: 'Demand',
      index_sets: ['Cities'],
      entries: [{ key: ['Denver'], value: 40 }], // Chicago's demand was not given
    },
  ],
  variables: [{ name: 'x', label: 'x' }],
  objective: { sense: 'minimize', name: 'Cost', expression: 'x' },
  missing_info: [{ param: 'budget', question: 'What is the budget?' }],
}

describe('inputKey', () => {
  it('names scalar and indexed inputs', () => {
    expect(inputKey(ask('budget'))).toBe('budget')
    expect(inputKey(ask('cost', ['Plant A', 'Chicago']))).toBe('cost[Plant A,Chicago]')
  })
})

describe('applyInputs', () => {
  it('fills a scalar value and an indexed entry without touching the original', () => {
    const out = applyInputs(model, [ask('budget'), ask('demand', ['Chicago'])], {
      budget: 500,
      'demand[Chicago]': 25,
    })
    expect(out.parameters![0].value).toBe(500)
    expect(out.parameters![1].entries).toEqual([
      { key: ['Denver'], value: 40 },
      { key: ['Chicago'], value: 25 },
    ])
    expect(out.missing_info).toEqual(model.missing_info) // kept, so the entry is traceable
    expect(model.parameters![0].value).toBeNull()
    expect(model.parameters![1].entries).toHaveLength(1)
  })

  it('replaces an existing entry instead of duplicating it and skips non-numbers', () => {
    const out = applyInputs(model, [ask('demand', ['Denver']), ask('budget')], {
      'demand[Denver]': 12,
      budget: Number.NaN,
    })
    expect(out.parameters![1].entries).toEqual([{ key: ['Denver'], value: 12 }])
    expect(out.parameters![0].value).toBeNull()
  })
})

describe('parseInput', () => {
  it.each([
    ['160', 160],
    [' 1,200 ', 1200],
    ['$2.50', 2.5],
    ['-3', -3],
    ['.5', 0.5],
    ['1e3', 1000],
  ])('reads %j as %d', (text, value) => {
    expect(parseInput(text)).toBe(value)
  })

  it.each(['', '  ', 'abc', '12abc', '1.2.3', '--1', 'Infinity', '1e999'])('rejects %j', (text) => {
    expect(parseInput(text)).toBeNull()
  })
})
