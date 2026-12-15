/** Tiny linear scale and tick helpers for the hand-built SVG plots. */

export interface LinearScale {
  (value: number): number
  invert(pixel: number): number
  domain: readonly [number, number]
  range: readonly [number, number]
}

export function linearScale(
  domain: readonly [number, number],
  range: readonly [number, number],
): LinearScale {
  const [d0, d1] = domain
  const [r0, r1] = range
  const span = d1 - d0 || 1
  const k = (r1 - r0) / span
  const scale = ((value: number) => r0 + (value - d0) * k) as LinearScale
  scale.invert = (pixel: number) => d0 + (pixel - r0) / k
  Object.assign(scale, { domain, range })
  return scale
}

/** A "nice" step (1, 2, 2.5 or 5 × 10^k) giving roughly `count` intervals over the span. */
export function niceStep(span: number, count: number, integer = false): number {
  if (!(span > 0) || !Number.isFinite(span)) return 1
  const raw = span / Math.max(1, count)
  const exp = Math.floor(Math.log10(raw))
  const base = 10 ** exp
  const m = raw / base
  const nice = m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10
  const step = nice * base
  return integer ? Math.max(1, Math.round(step)) : step
}

export function niceTicks(min: number, max: number, count: number, integer = false): number[] {
  if (!(max > min)) return [min]
  const step = niceStep(max - min, count, integer)
  const first = Math.ceil(min / step - 1e-9) * step
  const ticks: number[] = []
  for (let v = first; v <= max + step * 1e-9; v += step) {
    ticks.push(Math.abs(v) < step * 1e-9 ? 0 : Number(v.toPrecision(12)))
    if (ticks.length > 50) break
  }
  return ticks
}

/** Ray-casting point-in-polygon test (polygon in data coordinates). */
export function pointInPolygon(
  x: number,
  y: number,
  polygon: readonly (readonly [number, number])[],
) {
  let inside = false
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i]
    const [xj, yj] = polygon[j]
    const crosses = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi || 1e-300) + xi
    if (crosses) inside = !inside
  }
  return inside
}

/** Distance from point p to segment ab, in the same units as the inputs. */
export function distanceToSegment(
  p: readonly [number, number],
  a: readonly [number, number],
  b: readonly [number, number],
): number {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const len2 = dx * dx + dy * dy
  const t =
    len2 === 0 ? 0 : Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2))
  return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))
}
