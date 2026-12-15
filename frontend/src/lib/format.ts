/** Number and unit formatting shared by cards, sliders, tooltips and plots. */

const formatters = new Map<number, Intl.NumberFormat>()

function formatter(maxFractionDigits: number, minFractionDigits = 0): Intl.NumberFormat {
  const key = maxFractionDigits * 100 + minFractionDigits
  let f = formatters.get(key)
  if (!f) {
    f = new Intl.NumberFormat('en-US', {
      minimumFractionDigits: minFractionDigits,
      maximumFractionDigits: maxFractionDigits,
    })
    formatters.set(key, f)
  }
  return f
}

/** Snap float noise (59.9999999 → 60, -0 → 0) before display. */
export function tidy(value: number): number {
  const r = Math.round(value)
  if (Math.abs(value - r) < 1e-9 * Math.max(1, Math.abs(value))) return r === 0 ? 0 : r
  return value === 0 ? 0 : value
}

/** 3600 → "3,600", 0.123456 → "0.1235", 1e-12 → "0". Never scientific for normal ranges. */
export function formatNumber(value: number | null | undefined, maxDigits?: number): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  if (!Number.isFinite(value)) return value > 0 ? '∞' : '−∞'
  const v = tidy(value)
  const abs = Math.abs(v)
  if (abs !== 0 && abs < 1e-4) return v.toExponential(2).replace('-', '−')
  const digits = maxDigits ?? (abs >= 1000 ? 1 : abs >= 100 ? 2 : abs >= 1 ? 3 : 4)
  return formatter(digits).format(v).replace('-', '−')
}

/**
 * Attach a unit the way people write it: "$3,600", "$40 per unit", "160 hours", "12%".
 * Units are free text from the model, so anything unrecognised is appended verbatim.
 */
export function formatWithUnit(
  value: number | null | undefined,
  unit: string | null | undefined,
  maxDigits?: number,
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return formatNumber(value, maxDigits)
  }
  const u = (unit ?? '').trim()
  if (!u) return formatNumber(value, maxDigits)
  const sign = tidy(value) < 0 ? '−' : ''
  const num = formatNumber(Math.abs(value), maxDigits)
  const money = /^(\$|€|£|¥|₹)\s*(.*)$/.exec(u)
  if (money) {
    const rest = money[2].trim()
    const per = rest.startsWith('/') ? ` per ${rest.slice(1).trim()}` : rest ? ` ${rest}` : ''
    return `${sign}${money[1]}${formatMoney(Math.abs(value), num)}${per}`
  }
  if (u === '%' || u.toLowerCase() === 'percent') return `${sign}${num}%`
  const perUnit = u.startsWith('/') ? `per ${u.slice(1).trim()}` : u
  return `${sign}${num} ${perUnit}`
}

/** Whole amounts stay bare ($3,600); others show cents ($288.80, $0.125). */
function formatMoney(value: number, plain: string): string {
  const v = tidy(value)
  if (Number.isInteger(v) || v < 1e-4) return plain
  return formatter(v >= 1 ? 2 : 4, 2).format(v)
}

export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms)) return '—'
  if (ms < 1) return '<1 ms'
  if (ms < 100) return `${ms.toFixed(1)} ms`
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(2)} s`
}

export function formatPercent(ratio: number | null | undefined, digits = 1): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return '—'
  const pct = ratio * 100
  if (Math.abs(pct) < 0.005) return '0%'
  return `${pct.toFixed(pct >= 99.95 || Number.isInteger(tidy(pct)) ? 0 : digits)}%`
}

export function formatGap(gap: number | null | undefined): string {
  if (gap === null || gap === undefined) return '—'
  if (gap < 1e-9) return '0%'
  if (gap < 1e-4) return '<0.01%'
  return `${(gap * 100).toFixed(2)}%`
}

export function capitalize(text: string): string {
  return text ? text[0].toUpperCase() + text.slice(1) : text
}

/** "Maximum profit" / "Minimum total cost" from the objective name and sense. */
export function objectiveTitle(name: string, sense: 'maximize' | 'minimize'): string {
  const lead = sense === 'maximize' ? 'Maximum' : 'Minimum'
  const rest = name.trim()
  if (!rest) return lead
  const lowered = /^[A-Z][a-z]/.test(rest) ? rest[0].toLowerCase() + rest.slice(1) : rest
  return `${lead} ${lowered}`
}

/** Pretty-print a linear row such as "x + y ≤ 100" or "2x − 0.5y ≥ 3". */
export function formatLinear(
  coefs: readonly number[],
  names: readonly string[],
  sense: string,
  rhs: number,
): string {
  const parts: string[] = []
  coefs.forEach((c, i) => {
    const v = tidy(c)
    if (v === 0) return
    const abs = Math.abs(v)
    const coef = abs === 1 ? '' : formatNumber(abs)
    const term = `${coef}${names[i]}`
    if (parts.length === 0) parts.push(v < 0 ? `−${term}` : term)
    else parts.push(v < 0 ? `− ${term}` : `+ ${term}`)
  })
  const rel = sense === '<=' ? '≤' : sense === '>=' ? '≥' : '='
  return `${parts.join(' ') || '0'} ${rel} ${formatNumber(rhs)}`
}

export function pluralize(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`
}

// Plurals the suffix rules in singularUnit would get wrong (kept in step with the backend's
// app/analysis/links.py, which writes the same rates for the AI's explanations).
const IRREGULAR = new Map(
  Object.entries({
    people: 'person',
    children: 'child',
    men: 'man',
    women: 'woman',
    feet: 'foot',
    teeth: 'tooth',
    mice: 'mouse',
    geese: 'goose',
    loaves: 'loaf',
    halves: 'half',
    shelves: 'shelf',
    calves: 'calf',
    leaves: 'leaf',
    wolves: 'wolf',
    thieves: 'thief',
    knives: 'knife',
    lives: 'life',
    wives: 'wife',
  }),
)
const INVARIANT = new Set([
  'series',
  'species',
  'sheep',
  'fish',
  'deer',
  'aircraft',
  'data',
  'news',
])
const IE_WORDS = new Set(['calories', 'cookies', 'movies', 'brownies', 'pies', 'ties', 'smoothies'])
const OE_WORDS = new Set(['shoes', 'toes', 'canoes', 'hoes', 'oboes'])

/**
 * "hours" → "hour", "batteries" → "battery", "$" → "$1": the unit after "per" in a rate.
 * Anything that is not a single plural word ("kg", "tons of steel") is returned unchanged.
 */
export function singularUnit(unit: string): string {
  const u = unit.trim()
  if (/^(\$|€|£|¥|₹)$/.test(u)) return `${u}1`
  if (!/^[a-z]+$/i.test(u) || u.length <= 3) return u
  const lower = u.toLowerCase()
  if (INVARIANT.has(lower)) return u
  let single: string
  const irregular = IRREGULAR.get(lower)
  if (irregular) single = irregular
  else if (lower.endsWith('ies') && !IE_WORDS.has(lower)) single = `${lower.slice(0, -3)}y`
  else if (
    /(ches|shes|xes|sses|zzes)$/.test(lower) ||
    (lower.endsWith('oes') && !OE_WORDS.has(lower))
  )
    single = lower.slice(0, -2)
  else if (/(ss|us|is)$/.test(lower) || !lower.endsWith('s')) return u
  else single = lower.slice(0, -1)
  if (u === u.toUpperCase()) return single.toUpperCase()
  return u[0] === u[0].toUpperCase() ? single[0].toUpperCase() + single.slice(1) : single
}

/**
 * A marginal value such as "+$10 per hour": the objective change per unit of something.
 * The sign is always shown, since it carries the meaning.
 */
export function formatRate(
  value: number,
  objectiveUnit: string | null | undefined,
  perUnit: string | null | undefined,
): string {
  const v = tidy(value)
  const sign = v > 0 ? '+' : v < 0 ? '−' : ''
  const amount = formatWithUnit(Math.abs(v), objectiveUnit)
  return `${sign}${amount} per ${perUnit ? singularUnit(perUnit) : 'unit'}`
}

/** "100 – 200 hours", "≥ 550 cases", "any value". Nulls are open ends. */
export function formatRange(
  lower: number | null,
  upper: number | null,
  unit: string | null | undefined,
): string {
  if (lower === null && upper === null) return 'any value'
  if (lower === null) return `≤ ${formatWithUnit(upper, unit)}`
  if (upper === null) return `≥ ${formatWithUnit(lower, unit)}`
  if (tidy(lower) === tidy(upper)) return formatWithUnit(lower, unit)
  const money = /^(\$|€|£|¥|₹)\s*(.*)$/.exec((unit ?? '').trim())
  if (money) {
    // "$30 – $60 per unit": the symbol on both numbers, the "per" part once.
    const per = formatWithUnit(upper, unit).replace(/^−?(\$|€|£|¥|₹)[\d.,]+/, '')
    return `${formatWithUnit(lower, money[1])} – ${formatWithUnit(upper, money[1])}${per}`
  }
  return `${formatNumber(lower)} – ${formatWithUnit(upper, unit)}`
}
