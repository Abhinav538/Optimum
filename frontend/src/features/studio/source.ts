import type { FormulationSource } from '../../api/types'
import { formatDuration, pluralize } from '../../lib/format'

/** Short badge text for where the model came from. */
export function sourceLabel(source: FormulationSource): string {
  if (source.kind === 'gold') return 'Reference model'
  if (source.kind === 'recorded') return 'AI · recorded'
  return 'AI'
}

/**
 * One line of provenance for the badge tooltip, built only from what the server reported:
 * "Formulated by the AI in 12.4 s · 1 attempt · 2,310 output tokens".
 */
export function describeSource(source: FormulationSource): string {
  if (source.kind === 'gold') {
    return "The benchmark's hand-checked reference model (no API call)"
  }
  const parts = [
    source.elapsed_ms !== null
      ? `Formulated by the AI in ${formatDuration(source.elapsed_ms)}`
      : 'Formulated by the AI',
  ]
  if (source.attempts > 0) parts.push(pluralize(source.attempts, 'attempt'))
  const output = source.usage.output_tokens
  if (output) parts.push(`${output.toLocaleString('en-US')} output tokens`)
  if (source.kind === 'recorded') {
    const day = source.recorded_at?.slice(0, 10)
    parts.push(day ? `recorded ${day}, replayed without an API call` : 'replayed from a recording')
  }
  return parts.join(' · ')
}
