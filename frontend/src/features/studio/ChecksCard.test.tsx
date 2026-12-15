import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import type { Issue } from '../../api/types'
import { MISSING_LABOR_RESULT, PRODUCT_MIX_RESULT, clone } from '../../test/fixtures'
import { ChecksCard } from './ChecksCard'
import { useStudio } from './store'

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
})

describe('ChecksCard', () => {
  it('leaves missing numbers to the input card', () => {
    useStudio.setState({ result: clone(MISSING_LABOR_RESULT) })
    render(<ChecksCard />)
    expect(screen.getByText('Needs input')).toBeInTheDocument()
    expect(screen.queryByText('NEEDS_INPUT')).not.toBeInTheDocument()
    expect(screen.getByText(/apart from the missing numbers/i)).toBeInTheDocument()
  })

  it("shows the server's notes and what the AI's second draft fixed", () => {
    const repaired: Issue[] = [
      {
        severity: 'error',
        code: 'UNDEFINED_SYMBOL',
        message: "'labour' is not defined.",
        path: '/constraints/1/expression',
        start: null,
        end: null,
        hint: null,
      },
    ]
    useStudio.setState({
      result: clone(PRODUCT_MIX_RESULT),
      notes: ['Removed a value for labor_hours that the description does not give.'],
      repairedIssues: repaired,
    })
    render(<ChecksCard />)
    expect(screen.getByText(/removed a value for labor_hours/i)).toBeInTheDocument()
    const summary = screen.getByText(/first draft failed 1 check/i)
    fireEvent.click(summary)
    expect(screen.getByText("'labour' is not defined.")).toBeVisible()
    expect(screen.getByText('UNDEFINED_SYMBOL')).toBeInTheDocument()
  })
})
