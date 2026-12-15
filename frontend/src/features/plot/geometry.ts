/** Pure helpers for the feasible-region plot (kept separate so they are unit-testable). */

import type { Point, Region2D } from '../../api/types'
import { distanceToSegment, pointInPolygon } from '../../lib/scale'

/** Constant part of the objective in the 2D view (fixed variables + constant term). */
export function objectiveConstant(region: Region2D): number {
  const { value, coefficients } = region.objective
  if (value === null || !region.optimum) return 0
  return value - coefficients[0] * region.optimum[0] - coefficients[1] * region.optimum[1]
}

export function objectiveAt(region: Region2D, x: number, y: number): number {
  const [c1, c2] = region.objective.coefficients
  return c1 * x + c2 * y + objectiveConstant(region)
}

/** Inside the (viewport-clipped) feasible polygon, counting the boundary as inside. */
export function isFeasible(region: Region2D, x: number, y: number): boolean {
  const poly = region.polygon
  if (poly.length < 3) {
    if (poly.length === 0) return false
    const end = poly.length === 2 ? poly[1] : poly[0] // a single point is a zero-length segment
    return distanceToSegment([x, y], poly[0], end) < tolerance(region)
  }
  if (pointInPolygon(x, y, poly)) return true
  const tol = tolerance(region)
  return poly.some((p, i) => distanceToSegment([x, y], p, poly[(i + 1) % poly.length]) < tol)
}

function tolerance(region: Region2D): number {
  const vp = region.viewport
  return 1e-7 * Math.max(1, vp.xmax - vp.xmin, vp.ymax - vp.ymin)
}

/**
 * Thin integer lattice points so neighbouring dots stay at least `minGapPx` apart on screen.
 * Returns the kept points and the effective stride along each axis (in data units).
 */
export function thinLattice(
  points: readonly Point[],
  step: number,
  pxPerUnitX: number,
  pxPerUnitY: number,
  minGapPx = 7,
): { points: Point[]; strideX: number; strideY: number } {
  if (points.length === 0) return { points: [], strideX: step, strideY: step }
  const kx = Math.max(1, Math.ceil(minGapPx / Math.max(1e-9, step * pxPerUnitX)))
  const ky = Math.max(1, Math.ceil(minGapPx / Math.max(1e-9, step * pxPerUnitY)))
  if (kx === 1 && ky === 1) return { points: [...points], strideX: step, strideY: step }
  let x0 = Infinity
  let y0 = Infinity
  for (const [x, y] of points) {
    if (x < x0) x0 = x
    if (y < y0) y0 = y
  }
  const kept = points.filter(
    ([x, y]) => Math.round((x - x0) / step) % kx === 0 && Math.round((y - y0) / step) % ky === 0,
  )
  return { points: kept, strideX: step * kx, strideY: step * ky }
}

type Px = [number, number]

/** Axis-aligned box in pixels. */
export interface Box {
  x0: number
  y0: number
  x1: number
  y1: number
}

export interface LabelItem {
  key: string
  text: string
  /** Segment end points in pixels. */
  a: Px
  b: Px
  tone?: 'line' | 'objective'
}

export interface LabelBox {
  key: string
  x: number
  y: number
  anchor: 'start' | 'end'
  text: string
  tone: 'line' | 'objective'
}

export interface Obstacles {
  /** Every drawn line segment, keyed so a label can ignore its own line. */
  segments: { key: string; a: Px; b: Px }[]
  /** Markers, other text, overlays. */
  boxes: Box[]
}

/** Liang–Barsky test: does segment ab touch the box? */
export function segmentHitsBox(a: Px, b: Px, box: Box): boolean {
  let t0 = 0
  let t1 = 1
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const edges: [number, number][] = [
    [-dx, a[0] - box.x0],
    [dx, box.x1 - a[0]],
    [-dy, a[1] - box.y0],
    [dy, box.y1 - a[1]],
  ]
  for (const [p, q] of edges) {
    if (p === 0) {
      if (q < 0) return false
      continue
    }
    const r = q / p
    if (p < 0) {
      if (r > t1) return false
      if (r > t0) t0 = r
    } else {
      if (r < t0) return false
      if (r < t1) t1 = r
    }
  }
  return true
}

export const boxesOverlap = (p: Box, q: Box): boolean =>
  p.x0 < q.x1 && q.x0 < p.x1 && p.y0 < q.y1 && q.y0 < p.y1

const pad = (b: Box, d: number): Box => ({ x0: b.x0 - d, y0: b.y0 - d, x1: b.x1 + d, y1: b.y1 + d })

/** Fractions along a line (from its upper end) tried as label positions, in order. */
const CANDIDATES = [0.05, 0.14, 0.24, 0.36, 0.5, 0.65, 0.8]

interface Candidate {
  label: LabelBox
  rect: Box
}

function candidateAt(
  item: LabelItem,
  t: number,
  bounds: { left: number; right: number; top: number; bottom: number },
  lineHeight: number,
  charWidth: number,
): Candidate | null {
  const { a, b, text, key, tone = 'line' } = item
  const horizontal = Math.abs(a[1] - b[1]) < 1
  const [top, other] = horizontal ? (a[0] <= b[0] ? [a, b] : [b, a]) : a[1] < b[1] ? [a, b] : [b, a]
  const len = Math.hypot(other[0] - top[0], other[1] - top[1]) || 1
  const ux = (other[0] - top[0]) / len
  const uy = (other[1] - top[1]) / len
  // Normal on the upper side of the line (screen y grows downwards); right side if vertical.
  let nx = uy
  let ny = -ux
  if (ny > 1e-9 || (Math.abs(ny) <= 1e-9 && nx < 0)) {
    nx = -nx
    ny = -ny
  }
  const anchor: 'start' | 'end' = nx >= -1e-9 ? 'start' : 'end'
  const width = text.length * charWidth
  const along = Math.max(10, len * t)
  const cx = top[0] + ux * along
  const cy = top[1] + uy * along
  // Step away from the line until the text box clears it (matters for shallow lines).
  for (let offset = 6; offset <= 22; offset += 4) {
    const x = cx + nx * offset
    const y = cy + ny * offset + (ny < -0.7 ? 0 : 4)
    const rect: Box = {
      x0: anchor === 'start' ? x : x - width,
      x1: anchor === 'start' ? x + width : x,
      y0: y - lineHeight + 3,
      y1: y + 3,
    }
    if (segmentHitsBox(a, b, rect)) continue
    if (rect.x0 < bounds.left + 2 || rect.x1 > bounds.right - 2) return null
    if (rect.y0 < bounds.top || rect.y1 > bounds.bottom - 2) return null
    return { label: { key, x, y, anchor, text, tone }, rect }
  }
  return null
}

/**
 * Direct labels for line segments (pixel coordinates). Each label sits beside its own line, on
 * the upper side, with the text running away from the line. Candidate positions along the line
 * are scored by how many other lines, markers and labels they would cover; the first clear one
 * nearest the upper end wins. Labels with no in-bounds position are dropped (the legend still
 * names every line).
 */
export function placeLineLabels(
  items: LabelItem[],
  bounds: { left: number; right: number; top: number; bottom: number },
  obstacles: Obstacles = { segments: [], boxes: [] },
  lineHeight = 13,
  charWidth = 6.1,
): LabelBox[] {
  const placed: Box[] = []
  const out: LabelBox[] = []
  for (const item of items) {
    let best: (Candidate & { score: number }) | null = null
    for (const t of CANDIDATES) {
      const cand = candidateAt(item, t, bounds, lineHeight, charWidth)
      if (!cand) continue
      // Glyph widths are estimates, so test a slightly padded box.
      const padded = pad(cand.rect, 3)
      let score = t
      for (const seg of obstacles.segments) {
        if (seg.key !== item.key && segmentHitsBox(seg.a, seg.b, padded)) score += 10
      }
      for (const box of obstacles.boxes) if (boxesOverlap(box, padded)) score += 10
      for (const box of placed) if (boxesOverlap(box, padded)) score += 100
      if (!best || score < best.score) best = { ...cand, score }
      if (score < 1) break // nothing covered: the earliest such position is the best
    }
    if (best && best.score < 100) {
      out.push(best.label)
      placed.push(best.rect)
    }
  }
  return out
}

/**
 * Where the optimum's "(x, y)" label goes. Tries the four corners around the marker (up-right
 * first) and keeps the one that crosses the fewest lines; crossing the dashed objective line is
 * cheaper than crossing a constraint.
 */
export function placeOptimumLabel(
  at: Px,
  text: string,
  bounds: { left: number; right: number; top: number; bottom: number },
  segments: Obstacles['segments'] = [],
  charWidth = 7,
): { x: number; y: number; anchor: 'start' | 'end'; rect: Box } {
  const width = text.length * charWidth
  const corners: [dx: 1 | -1, dy: 1 | -1][] = [
    [1, -1],
    [-1, -1],
    [1, 1],
    [-1, 1],
  ]
  let best: { x: number; y: number; anchor: 'start' | 'end'; rect: Box; score: number } | null =
    null
  corners.forEach(([dx, dy], order) => {
    const x = at[0] + dx * 12
    const y = dy < 0 ? at[1] - 10 : at[1] + 20
    const anchor: 'start' | 'end' = dx > 0 ? 'start' : 'end'
    const rect: Box = {
      x0: anchor === 'start' ? x : x - width,
      x1: anchor === 'start' ? x + width : x,
      y0: y - 12,
      y1: y + 3,
    }
    const inside =
      rect.x0 >= bounds.left + 2 &&
      rect.x1 <= bounds.right - 2 &&
      rect.y0 >= bounds.top &&
      rect.y1 <= bounds.bottom - 2
    let score = order * 0.1 + (inside ? 0 : 1000)
    const padded = pad(rect, 2)
    for (const seg of segments) {
      if (segmentHitsBox(seg.a, seg.b, padded)) score += seg.key === 'objective' ? 4 : 10
    }
    if (!best || score < best.score) best = { x, y, anchor, rect, score }
  })
  const { x, y, anchor, rect } = best!
  return { x, y, anchor, rect }
}
