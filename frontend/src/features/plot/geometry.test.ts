import { describe, expect, it } from 'vitest'

import { PRODUCT_MIX_RESULT } from '../../test/fixtures'
import {
  isFeasible,
  objectiveAt,
  placeLineLabels,
  placeOptimumLabel,
  segmentHitsBox,
  thinLattice,
} from './geometry'

const region = PRODUCT_MIX_RESULT.plot!.region!
const bounds = { left: 0, right: 400, top: 0, bottom: 300 }

describe('region helpers', () => {
  it('evaluates the objective and feasibility in the plane', () => {
    expect(objectiveAt(region, 60, 40)).toBe(3600)
    expect(objectiveAt(region, 80, 0)).toBe(3200)
    expect(isFeasible(region, 60, 40)).toBe(true) // optimum, on the boundary
    expect(isFeasible(region, 10, 10)).toBe(true)
    expect(isFeasible(region, 70, 40)).toBe(false) // violates both limits
  })

  it('treats a region squeezed to a segment or a point as feasible only there', () => {
    const segment = {
      ...region,
      polygon: [
        [0, 0],
        [10, 0],
      ] as [number, number][],
    }
    expect(isFeasible(segment, 5, 0)).toBe(true)
    expect(isFeasible(segment, 5, 1)).toBe(false)
    const point = { ...region, polygon: [[30, 25]] as [number, number][] }
    expect(isFeasible(point, 30, 25)).toBe(true)
    expect(isFeasible(point, 30, 26)).toBe(false)
    expect(isFeasible({ ...region, polygon: [] }, 0, 0)).toBe(false)
  })

  it('thins the integer lattice to a readable density', () => {
    const points = region.lattice!.points
    const dense = thinLattice(points, region.lattice!.step, 10, 10)
    expect(dense.points).toHaveLength(points.length)
    const thin = thinLattice(points, region.lattice!.step, 1, 1, 8)
    expect(thin.points.length).toBeLessThan(points.length / 4)
    expect(thin.strideX).toBe(8)
  })
})

describe('label placement', () => {
  it('detects segment/box intersections', () => {
    const box = { x0: 10, y0: 10, x1: 20, y1: 20 }
    expect(segmentHitsBox([0, 15], [30, 15], box)).toBe(true)
    expect(segmentHitsBox([0, 0], [5, 30], box)).toBe(false)
    expect(segmentHitsBox([12, 12], [14, 14], box)).toBe(true) // fully inside
  })

  it('places a label beside its own line without covering a crossing line', () => {
    // A descending line, and a second line cutting across its upper end.
    const own = { key: 'own', text: 'Production capacity', a: [0, 100], b: [300, 260] } as const
    const crossing = {
      key: 'other',
      a: [0, 140] as [number, number],
      b: [200, 20] as [number, number],
    }
    const [label] = placeLineLabels([{ ...own, a: [...own.a], b: [...own.b] }], bounds, {
      segments: [{ key: 'own', a: [0, 100], b: [300, 260] }, crossing],
      boxes: [],
    })
    expect(label).toBeDefined()
    const width = label.text.length * 6.1
    const rect = { x0: label.x, x1: label.x + width, y0: label.y - 10, y1: label.y + 3 }
    expect(segmentHitsBox(crossing.a, crossing.b, rect)).toBe(false)
    expect(segmentHitsBox([0, 100], [300, 260], rect)).toBe(false)
    // Upper side of a descending line, text running to the right.
    expect(label.anchor).toBe('start')
    expect(label.y).toBeLessThan(100 + ((label.x - 0) * 160) / 300)
  })

  it('drops labels that collide with ones already placed', () => {
    const line = { a: [0, 50] as [number, number], b: [400, 50] as [number, number] }
    const labels = placeLineLabels(
      [
        { key: 'a', text: 'First', ...line },
        { key: 'b', text: 'Second', ...line },
      ],
      bounds,
    )
    const [first, second] = labels
    expect(first.text).toBe('First')
    // The second label found another spot along the line rather than overprinting.
    expect(second === undefined || Math.abs(second.x - first.x) > 30).toBe(true)
  })

  it('moves the optimum label off a constraint line', () => {
    const at: [number, number] = [200, 200]
    const blocking = {
      key: 'line',
      a: [180, 150] as [number, number],
      b: [320, 210] as [number, number],
    }
    const placed = placeOptimumLabel(at, '(60, 40)', bounds, [blocking])
    expect(segmentHitsBox(blocking.a, blocking.b, placed.rect)).toBe(false)
    expect(placeOptimumLabel(at, '(60, 40)', bounds).anchor).toBe('start') // default: up-right
  })
})
