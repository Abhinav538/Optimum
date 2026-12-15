import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ModelResult } from '../../api/types'
import { INFEASIBLE_RESULT, UNBOUNDED_RESULT, clone } from '../../test/fixtures'
import { useStudio } from '../studio/store'
import { DiagnosisPanel } from './DiagnosisPanel'

const RAISE_CARPENTRY = 'Raise Carpentry hours from 160 to 185 hours (+25)'

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
})

function show(result: ModelResult = clone(INFEASIBLE_RESULT), resolving = false) {
  const setOverride = vi.fn()
  useStudio.setState({ result, phase: 'ready', resolving, setOverride })
  const { unmount } = render(<DiagnosisPanel diagnosis={result.diagnosis!} />)
  return { setOverride, unmount }
}

describe('DiagnosisPanel', () => {
  it('names the conflicting constraints and the fixes, smallest first', () => {
    show()
    expect(screen.getByText(/No plan satisfies every constraint/)).toBeInTheDocument()
    for (const [title, expression] of [
      ['Carpentry hours', '2x + 5y ≤ 160'],
      ['Chair contract', 'x ≥ 30'],
      ['Table contract', 'y ≥ 25'],
    ]) {
      const row = screen.getByText(title).closest('li')!
      expect(within(row).getByText(expression)).toBeInTheDocument()
    }
    expect(screen.getByText('Any one of these fixes it')).toBeInTheDocument()
    const smallest = screen.getByText(RAISE_CARPENTRY).closest('li')!
    expect(within(smallest).getByText('Smallest change')).toBeInTheDocument()
    expect(within(smallest).getByText('15.6% change')).toBeInTheDocument()
    expect(screen.getByText('Lower Table contract from 25 to 20 tables (−5)')).toBeInTheDocument()
    expect(screen.getAllByText('Smallest change')).toHaveLength(1)
  })

  it('moves the slider when a fix is applied', () => {
    const { setOverride } = show()
    const smallest = screen.getByText(RAISE_CARPENTRY).closest('li')!
    fireEvent.click(within(smallest).getByRole('button', { name: 'Apply' }))
    expect(setOverride).toHaveBeenCalledExactlyOnceWith('param:carpentry_hours', 185)
  })

  it('offers Apply only for limits that have a slider', () => {
    const result = clone(INFEASIBLE_RESULT)
    result.tunables = result.tunables.filter((t) => t.id !== 'param:min_chairs')
    show(result)
    expect(screen.getAllByRole('button', { name: 'Apply' })).toHaveLength(2)
  })

  it('disables the fixes while a re-solve is running', () => {
    show(clone(INFEASIBLE_RESULT), true)
    for (const button of screen.getAllByRole('button', { name: 'Apply' })) {
      expect(button).toBeDisabled()
    }
  })

  it('applies a combined fix in one go', () => {
    const result = clone(INFEASIBLE_RESULT)
    const diagnosis = result.diagnosis!
    diagnosis.combined_fix = diagnosis.fixes.slice(0, 2)
    diagnosis.fixes = []
    const { setOverride } = show(result)
    expect(screen.getByText('These fix it together')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Apply all' }))
    expect(setOverride.mock.calls).toEqual([
      ['param:carpentry_hours', 185],
      ['param:min_tables', 20],
    ])
  })

  it('highlights the constraint a row refers to', () => {
    show()
    const row = screen.getByText('Chair contract').closest('li')!
    fireEvent.pointerEnter(row)
    expect(useStudio.getState().hover.constraintId).toBe('chair_contract')
    fireEvent.pointerLeave(row)
    expect(useStudio.getState().hover.constraintId).toBeNull()
  })

  it('releases the highlight when a fix replaces the panel under a still pointer', () => {
    const { unmount } = show()
    fireEvent.pointerEnter(screen.getByText(RAISE_CARPENTRY).closest('li')!)
    expect(useStudio.getState().hover.constraintId).toBe('carpentry')
    unmount() // the re-solve found a plan, so the diagnosis is gone; no pointerleave
    expect(useStudio.getState().hover.constraintId).toBeNull()
  })

  it('leaves a highlight set elsewhere alone when it unmounts', () => {
    const { unmount } = show()
    useStudio.getState().hoverConstraint('carpentry') // e.g. from the constraint list
    unmount()
    expect(useStudio.getState().hover.constraintId).toBe('carpentry')
  })

  it('shows the direction in which an unbounded objective grows', () => {
    show(clone(UNBOUNDED_RESULT))
    expect(screen.getByText(/can increase without limit/)).toBeInTheDocument()
    expect(screen.getByText('Direction of unlimited improvement')).toBeInTheDocument()
    expect(screen.getByText('Cakes').closest('li')).toHaveTextContent('0.5 per step')
    expect(screen.getByText('Cupcakes').closest('li')).toHaveTextContent('1 per step')
    expect(screen.getAllByLabelText('increases')).toHaveLength(2)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})
