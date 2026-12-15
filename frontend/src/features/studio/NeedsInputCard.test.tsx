import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { MISSING_LABOR_RESULT, PRODUCT_MIX_RESULT, clone } from '../../test/fixtures'
import { NeedsInputCard } from './NeedsInputCard'
import { useStudio } from './store'

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
})

describe('NeedsInputCard', () => {
  it('asks for the missing number and solves with what the user typed', () => {
    const provideInputs = vi.fn()
    useStudio.setState({ result: clone(MISSING_LABOR_RESULT), phase: 'ready', provideInputs })
    render(<NeedsInputCard />)

    const field = screen.getByRole('textbox', { name: 'How many labor hours are available?' })
    expect(field).toHaveFocus()
    expect(screen.getByText('hours')).toBeInTheDocument()
    expect(screen.getByText('1 number needed')).toBeInTheDocument()

    fireEvent.change(field, { target: { value: 'lots' } })
    expect(field).toHaveAttribute('aria-invalid', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Solve' }))
    expect(provideInputs).not.toHaveBeenCalled()

    fireEvent.change(field, { target: { value: '1,60' } })
    fireEvent.change(field, { target: { value: '160' } })
    fireEvent.submit(field.closest('form')!)
    expect(provideInputs).toHaveBeenCalledWith({ labor_hours: 160 })
  })

  it('flags an empty field only after an attempt to solve', () => {
    const provideInputs = vi.fn()
    useStudio.setState({ result: clone(MISSING_LABOR_RESULT), phase: 'ready', provideInputs })
    render(<NeedsInputCard />)
    const field = screen.getByRole('textbox', { name: /labor hours/i })
    expect(field).toHaveAttribute('aria-invalid', 'false')
    fireEvent.click(screen.getByRole('button', { name: 'Solve' }))
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(provideInputs).not.toHaveBeenCalled()
  })

  it('stays hidden when nothing is missing', () => {
    useStudio.setState({ result: clone(PRODUCT_MIX_RESULT), phase: 'ready' })
    const { container } = render(<NeedsInputCard />)
    expect(container).toBeEmptyDOMElement()
  })
})
