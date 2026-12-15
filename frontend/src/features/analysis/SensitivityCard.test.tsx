import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import type { ModelResult } from '../../api/types'
import { PRODUCT_MIX_RESULT, clone } from '../../test/fixtures'
import transportation from '../../test/fixtures/transportation_result.json'
import { useStudio } from '../studio/store'
import { SensitivityCard } from './SensitivityCard'

const TRANSPORTATION_RESULT = transportation as unknown as ModelResult

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
})

function show(result: ModelResult) {
  useStudio.setState({ result, phase: 'ready' })
  return render(<SensitivityCard />)
}

describe('SensitivityCard', () => {
  it('prices the reference limits and ranges the profits', () => {
    show(clone(PRODUCT_MIX_RESULT))
    expect(screen.getByText('LP relaxation')).toBeInTheDocument()
    expect(screen.getByText('+$20 per unit')).toBeInTheDocument()
    expect(screen.getByText('for 80 – 160 units')).toBeInTheDocument()
    expect(screen.getByText('+$10 per hour')).toBeInTheDocument()
    expect(screen.getByText('for 100 – 200 hours')).toBeInTheDocument()
    expect(screen.getByText('2x + y ≤ 160')).toBeInTheDocument()
    expect(screen.getByText('$40 per unit')).toBeInTheDocument()
    expect(screen.getByText('optimal for $30 – $60 per unit')).toBeInTheDocument()
    expect(screen.getByText('optimal for $20 – $40 per unit')).toBeInTheDocument()
    expect(screen.getByText(/reaches the same optimum \(3,600\)/)).toBeInTheDocument()
  })

  it('links a binding limit to its line in the plot', () => {
    show(clone(PRODUCT_MIX_RESULT))
    const row = screen.getByText('Available labor').closest('li')!
    fireEvent.pointerEnter(row)
    expect(useStudio.getState().hover.constraintId).toBe('labor')
    fireEvent.pointerLeave(row)
    expect(useStudio.getState().hover.constraintId).toBeNull()
  })

  it('folds slack limits and unused routes of an exact LP', () => {
    show(clone(TRANSPORTATION_RESULT))
    expect(screen.getByText('Exact')).toBeInTheDocument()
    expect(screen.getByText('1 limit has room to spare')).toBeInTheDocument()
    expect(screen.getByText('50 cases unused')).toBeInTheDocument()
    expect(screen.getByText('2 not in the plan')).toBeInTheDocument()
    expect(screen.getByText('+$36 per case')).toBeInTheDocument()
  })

  it('shortens long lists until asked', () => {
    const result = clone(PRODUCT_MIX_RESULT)
    const [first] = result.sensitivity!.rows
    result.sensitivity!.rows = Array.from({ length: 8 }, (_, i) => ({
      ...first,
      index: i,
      id: `limit_${i}`,
      title: `Limit ${i}`,
    }))
    show(result)
    expect(screen.queryByText('Limit 7')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show all 8' }))
    expect(screen.getByText('Limit 7')).toBeInTheDocument()
  })

  it('renders nothing without a report', () => {
    const result = clone(PRODUCT_MIX_RESULT)
    result.sensitivity = null
    const { container } = show(result)
    expect(container).toBeEmptyDOMElement()
  })
})
