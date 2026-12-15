import { useCallback, useEffect, useMemo, useRef } from 'react'

import type { ModelIR, NeededInput } from '../../api/types'
import { constraintColors } from '../../lib/palette'
import { useStudio } from './store'

/** The model currently on screen: the solved (effective) IR, else the base IR. */
export function useActiveIr(): ModelIR | null {
  const resultIr = useStudio((s) => s.result?.ir ?? null)
  const baseIr = useStudio((s) => s.baseIr)
  return resultIr ?? baseIr
}

/** constraint id -> series colour, by position in the IR (stable across re-solves). */
export function useConstraintColors(): ReadonlyMap<string, string> {
  const ir = useActiveIr()
  const ids = (ir?.constraints ?? []).map((c) => c.id).join('\u0000')
  return useMemo(() => constraintColors(ids ? ids.split('\u0000') : []), [ids])
}

export interface HoverHandlers {
  onPointerEnter: () => void
  onPointerLeave: () => void
}

/**
 * Pointer handlers that link a row to a constraint, so its plot line, model row and source
 * phrase light up together. Call once per component and spread `link(id)` on each row.
 *
 * If the component unmounts while one of its rows is hovered, the link is released: a
 * re-solve can replace the rows under a pointer that has not moved (an "Apply" button inside
 * the row, say), and then no pointerleave ever fires.
 */
export function useHoverLink(): (id: string | null) => HoverHandlers {
  const hoverConstraint = useStudio((s) => s.hoverConstraint)
  const owned = useRef<string | null>(null)
  useEffect(
    () => () => {
      const { hover, hoverConstraint: release } = useStudio.getState()
      if (owned.current !== null && hover.constraintId === owned.current) release(null)
    },
    [],
  )
  return useCallback(
    (id: string | null) => ({
      onPointerEnter: () => {
        owned.current = id
        hoverConstraint(id)
      },
      onPointerLeave: () => {
        owned.current = null
        hoverConstraint(null)
      },
    }),
    [hoverConstraint],
  )
}

const NO_INPUTS: NeededInput[] = []

/** Numbers the description did not give (empty once the user has entered them). */
export function useNeededInputs(): NeededInput[] {
  return useStudio((s) => s.result?.validation.needs_input ?? NO_INPUTS)
}

/**
 * True when the model is complete apart from numbers the user still has to enter, so empty
 * panels can say "waiting for input" rather than "fix the errors".
 */
export function useOnlyMissingInputs(): boolean {
  return useStudio((s) => {
    const report = s.result?.validation
    if (!report || report.needs_input.length === 0) return false
    return report.issues.every((i) => i.severity !== 'error' || i.code === 'NEEDS_INPUT')
  })
}
