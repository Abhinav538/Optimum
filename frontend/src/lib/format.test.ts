import { describe, expect, it } from 'vitest'

import {
  formatDuration,
  formatGap,
  formatLinear,
  formatNumber,
  formatPercent,
  formatRange,
  formatRate,
  formatWithUnit,
  objectiveTitle,
  singularUnit,
  tidy,
} from './format'

describe('formatNumber', () => {
  it.each([
    [3600, '3,600'],
    [60, '60'],
    [-0, '0'],
    [59.99999999999, '60'],
    [0.1234567, '0.1235'],
    [12.34567, '12.346'],
    [153.675, '153.68'],
    [1234567.89, '1,234,567.9'],
    [-40, '−40'],
    [1e-12, '0'],
    [2e-5, '2.00e−5'],
    [Number.POSITIVE_INFINITY, '∞'],
    [null, '—'],
  ])('%s → %s', (value, expected) => {
    expect(formatNumber(value)).toBe(expected)
  })

  it('snaps float noise', () => {
    expect(tidy(-0)).toBe(0)
    expect(Object.is(tidy(-1e-12), 0)).toBe(true)
    expect(tidy(2.5)).toBe(2.5)
  })
})

describe('formatWithUnit', () => {
  it.each([
    [3600, '$', '$3,600'],
    [40, '$/unit', '$40 per unit'],
    [-1200, '$', '−$1,200'],
    [160, 'hours', '160 hours'],
    [12.5, '%', '12.5%'],
    [100, 'units', '100 units'],
    [3, null, '3'],
    [2, '/day', '2 per day'],
    [288.8, '$', '$288.80'],
    [34187.5, '$', '$34,187.50'],
    [13.3333, '$/hour', '$13.33 per hour'],
    [0.125, '$/kg', '$0.125 per kg'],
    [0.5, '€', '€0.50'],
  ])('%s %s → %s', (value, unit, expected) => {
    expect(formatWithUnit(value, unit)).toBe(expected)
  })
})

describe('small formatters', () => {
  it('formats durations, gaps and percentages', () => {
    expect(formatDuration(0.4)).toBe('<1 ms')
    expect(formatDuration(14.72)).toBe('14.7 ms')
    expect(formatDuration(1520)).toBe('1.52 s')
    expect(formatGap(0)).toBe('0%')
    expect(formatGap(0.0123)).toBe('1.23%')
    expect(formatPercent(1)).toBe('100%')
    expect(formatPercent(0.625)).toBe('62.5%')
  })

  it('builds objective titles', () => {
    expect(objectiveTitle('Profit', 'maximize')).toBe('Maximum profit')
    expect(objectiveTitle('Total shipping cost', 'minimize')).toBe('Minimum total shipping cost')
    expect(objectiveTitle('NPV', 'maximize')).toBe('Maximum NPV')
  })

  it('pretty-prints linear rows', () => {
    expect(formatLinear([1, 1], ['x', 'y'], '<=', 100)).toBe('x + y ≤ 100')
    expect(formatLinear([2, -0.5], ['x', 'y'], '>=', 3)).toBe('2x − 0.5y ≥ 3')
    expect(formatLinear([0, -1], ['x', 'y'], '==', 0)).toBe('−y = 0')
  })
})

describe('rates and ranges', () => {
  it('singularizes the unit after "per"', () => {
    const cases: Record<string, string> = {
      hours: 'hour',
      cases: 'case',
      nurses: 'nurse',
      days: 'day',
      boxes: 'box',
      batches: 'batch',
      glasses: 'glass',
      potatoes: 'potato',
      shoes: 'shoe',
      batteries: 'battery',
      facilities: 'facility',
      calories: 'calorie',
      loaves: 'loaf',
      people: 'person',
      series: 'series',
      status: 'status',
      Units: 'Unit',
      UNITS: 'UNIT',
      kg: 'kg',
      'tons of steel': 'tons of steel',
      $: '$1',
    }
    for (const [plural, single] of Object.entries(cases)) {
      expect(singularUnit(plural), plural).toBe(single)
    }
  })

  it('always signs a marginal value', () => {
    expect(formatRate(20, '$', 'units')).toBe('+$20 per unit')
    expect(formatRate(-12.5, '$', 'hours')).toBe('−$12.50 per hour')
    expect(formatRate(0, '$', 'hours')).toBe('$0 per hour')
    expect(formatRate(3, null, null)).toBe('+3 per unit')
  })

  it('formats ranges with open ends', () => {
    expect(formatRange(null, null, 'hours')).toBe('any value')
    expect(formatRange(null, 160, 'units')).toBe('≤ 160 units')
    expect(formatRange(550, null, 'cases')).toBe('≥ 550 cases')
    expect(formatRange(100, 200, 'hours')).toBe('100 – 200 hours')
    expect(formatRange(5, 5, 'hours')).toBe('5 hours')
    expect(formatRange(30, 60, '$/unit')).toBe('$30 – $60 per unit')
    expect(formatRange(-10, 20, '$')).toBe('−$10 – $20')
  })
})
