import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { INFEASIBLE_RESULT, PRODUCT_MIX_RESULT, UNBOUNDED_RESULT, clone } from '../../test/fixtures'
import { ResultsCard } from './ResultsCard'
import { useStudio } from './store'

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
})

describe('ResultsCard', () => {
  it('shows the reference optimum exactly as specified', () => {
    useStudio.setState({ result: clone(PRODUCT_MIX_RESULT), phase: 'ready' })
    render(<ResultsCard />)
    const objective = screen.getByTestId('objective-value')
    expect(within(objective).getByText('Maximum profit')).toBeInTheDocument()
    expect(within(objective).getByText('$3,600')).toBeInTheDocument()
    expect(screen.getByText('Optimal Product A')).toBeInTheDocument()
    expect(screen.getByText('60 units')).toBeInTheDocument()
    expect(screen.getByText('Optimal Product B')).toBeInTheDocument()
    expect(screen.getByText('40 units')).toBeInTheDocument()
    expect(screen.getByText('Optimal')).toBeInTheDocument()
    expect(screen.getByText('HiGHS 1.16.1')).toBeInTheDocument()
  })

  it('explains infeasible results instead of showing numbers', () => {
    const result = clone(PRODUCT_MIX_RESULT)
    Object.assign(result.solution!, {
      status: 'infeasible',
      status_message: 'No solution satisfies every constraint.',
      objective: null,
    })
    useStudio.setState({ result, phase: 'ready' })
    render(<ResultsCard />)
    expect(screen.getByText('Infeasible')).toBeInTheDocument()
    expect(screen.getByText('No solution satisfies every constraint.')).toBeInTheDocument()
    expect(screen.queryByTestId('objective-value')).not.toBeInTheDocument()
  })

  it('diagnoses an infeasible model', () => {
    useStudio.setState({ result: clone(INFEASIBLE_RESULT), phase: 'ready' })
    render(<ResultsCard />)
    expect(screen.getByText('Infeasible')).toBeInTheDocument()
    expect(screen.getByTestId('diagnosis')).toHaveTextContent('Carpentry hours')
    expect(screen.queryByTestId('objective-value')).not.toBeInTheDocument()
  })

  it('says when a feasibility check settled an ambiguous status', () => {
    useStudio.setState({ result: clone(UNBOUNDED_RESULT), phase: 'ready' })
    render(<ResultsCard />)
    expect(screen.getByText('Unbounded')).toBeInTheDocument()
    expect(screen.getByTestId('diagnosis')).toHaveTextContent('Direction of unlimited improvement')
    expect(screen.getByText(/a feasibility check showed it is unbounded/)).toBeInTheDocument()
  })

  it('explains a solver that cannot take the model and offers Auto', () => {
    const result = clone(PRODUCT_MIX_RESULT)
    result.solution = null
    result.validation.ok = false
    result.validation.issues.push({
      code: 'SOLVER_UNAVAILABLE',
      severity: 'error',
      message:
        'GLOP 9.15 (OR-Tools) cannot solve this model: GLOP solves linear programs only, and this model has integer variables',
      path: '/solver',
      start: null,
      end: null,
      hint: null,
    })
    const setSolver = vi.fn()
    useStudio.setState({ result, phase: 'ready', solver: 'glop', setSolver })
    render(<ResultsCard />)
    expect(screen.getByText(/GLOP solves linear programs only/)).toBeInTheDocument()
    expect(screen.queryByText(/validation errors/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use Auto' }))
    expect(setSolver).toHaveBeenCalledWith('auto')
  })

  it('says why a model with validation errors was not solved', () => {
    const result = clone(PRODUCT_MIX_RESULT)
    result.solution = null
    result.validation.ok = false
    useStudio.setState({ result, phase: 'ready' })
    render(<ResultsCard />)
    expect(screen.getByText('Not solved')).toBeInTheDocument()
  })
})
