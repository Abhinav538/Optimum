import { describe, expect, it } from 'vitest'

import { distanceToSegment, linearScale, niceStep, niceTicks, pointInPolygon } from './scale'

describe('scales and ticks', () => {
  it('maps and inverts', () => {
    const s = linearScale([0, 120], [56, 656])
    expect(s(0)).toBe(56)
    expect(s(60)).toBe(356)
    expect(s.invert(356)).toBe(60)
    const flipped = linearScale([0, 200], [400, 16])
    expect(flipped(200)).toBe(16)
  })

  it('chooses nice steps and ticks', () => {
    expect(niceStep(120, 6)).toBe(20)
    expect(niceStep(200, 8)).toBe(25)
    expect(niceStep(3, 10, true)).toBe(1)
    expect(niceTicks(0, 120, 6)).toEqual([0, 20, 40, 60, 80, 100, 120])
    expect(niceTicks(0, 1, 4)).toEqual([0, 0.25, 0.5, 0.75, 1])
    expect(niceTicks(-0.3, 0.3, 3)).toEqual([-0.2, 0, 0.2])
  })

  it('tests polygon membership and segment distance', () => {
    const region: [number, number][] = [
      [0, 0],
      [80, 0],
      [60, 40],
      [0, 100],
    ]
    expect(pointInPolygon(30, 30, region)).toBe(true)
    expect(pointInPolygon(90, 30, region)).toBe(false)
    expect(distanceToSegment([0, 5], [0, 0], [10, 0])).toBe(5)
    expect(distanceToSegment([15, 0], [0, 0], [10, 0])).toBe(5)
  })
})
