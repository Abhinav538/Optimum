import type { ModelIR, NeededInput } from '../../api/types'

/** Stable key for one asked-for number: "labor_hours" or "demand[Chicago]". */
export const inputKey = (input: Pick<NeededInput, 'param' | 'key'>): string =>
  input.key.length ? `${input.param}[${input.key.join(',')}]` : input.param

export const sameKey = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((x, i) => x === b[i])

/**
 * The model with the numbers the user entered filled in: a scalar parameter gets its value,
 * an indexed one gets the missing entry. The model stays the single source of truth (the
 * formulation shows the entered values), and `missing_info` is kept, so the validator can note
 * that the value was entered by hand rather than read from the description.
 */
export function applyInputs(
  ir: ModelIR,
  needed: NeededInput[],
  values: Record<string, number>,
): ModelIR {
  const out = structuredClone(ir)
  for (const input of needed) {
    const value = values[inputKey(input)]
    if (value === undefined || !Number.isFinite(value)) continue
    const param = out.parameters?.find((p) => p.name === input.param)
    if (!param) continue
    if (input.key.length === 0) {
      param.value = value
    } else {
      const entries = (param.entries ?? []).filter((e) => !sameKey(e.key, input.key))
      param.entries = [...entries, { key: input.key, value }]
    }
  }
  return out
}

/**
 * A number typed into an input field: "160", "1,200", "$2.50", "-3" or "1e3". Blank or
 * anything else is null.
 */
export function parseInput(text: string): number | null {
  const cleaned = text
    .trim()
    .replace(/^[$€£]/, '')
    .replace(/[,_\s]/g, '')
  if (!cleaned || !/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(cleaned)) return null
  const value = Number(cleaned)
  return Number.isFinite(value) ? value : null
}
