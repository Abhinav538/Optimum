/**
 * Constraint-line colors, validated with the dataviz palette checker against the card surface
 * (#111114, dark mode): adjacent-pair CVD ΔE ≥ 10, normal-vision ΔE ≥ 21, contrast ≥ 3:1.
 *
 * Colors follow the constraint's position in the model (never its rank or visibility), so
 * hiding or re-solving never repaints a line. Violet is deliberately absent: it is the UI
 * accent, used for the feasible region and the optimum.
 */
export const SERIES = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23'] as const
export const SERIES_OVERFLOW = '#8a8a93'

export const ACCENT = '#8b7cf6'
export const SURFACE = '#111114'
export const INK = '#ededed'
export const INK_2 = '#a1a1aa'
export const INK_3 = '#86868f'
export const GRID = '#222227'
export const AXIS = '#3f3f46'

export function seriesColor(index: number): string {
  return index >= 0 && index < SERIES.length ? SERIES[index] : SERIES_OVERFLOW
}

/** constraint id -> color, by the constraint's order in the IR. */
export function constraintColors(ids: readonly string[]): Map<string, string> {
  return new Map(ids.map((id, i) => [id, seriesColor(i)]))
}
