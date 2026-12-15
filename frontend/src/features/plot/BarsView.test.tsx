import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { ModelResult } from '../../api/types'
import { constraintColors } from '../../lib/palette'
import transport from '../../test/fixtures/transportation_result.json'
import { BarsView } from './BarsView'

const result = transport as unknown as ModelResult
const plot = result.plot!

describe('BarsView (transportation, 6 variables)', () => {
  it('groups indexed instances under their variable and constraint names', () => {
    render(
      <BarsView
        variables={plot.variables}
        utilization={plot.utilization}
        colors={constraintColors(['supply_limit', 'demand_met'])}
        variableInfo={new Map([['ship', { label: 'Cases shipped', unit: 'cases' }]])}
        constraintNames={
          new Map([
            ['supply_limit', 'Plant supply'],
            ['demand_met', 'Market demand'],
          ])
        }
        hoveredConstraint={null}
        onHoverConstraint={vi.fn()}
      />,
    )
    const values = screen.getByRole('region', { name: 'Variable values' })
    expect(within(values).getByText('Cases shipped (cases)')).toBeInTheDocument()
    expect(within(values).getByText('Seattle, Chicago')).toBeInTheDocument()
    expect(within(values).getByText('300')).toBeInTheDocument()

    const util = screen.getByRole('region', { name: 'Constraint utilization' })
    expect(within(util).getByText('Plant supply')).toBeInTheDocument()
    expect(within(util).getByText('Market demand')).toBeInTheDocument()
    // Seattle ships its full 350 cases; San Diego uses 550 of 600.
    expect(within(util).getByText('91.7%')).toBeInTheDocument()
    expect(within(util).getAllByText('BINDING')).toHaveLength(4)
  })

  it('shows both sides of a row that has no meaningful percentage', () => {
    const row = plot.utilization[0]
    render(
      <BarsView
        variables={plot.variables}
        utilization={[
          // A closed center: shipped 0 ≤ capacity·open 0. Its solver row reads 0 ≤ 0 too.
          { ...row, row_index: 0, sense: '<=', left: 0, right: 0, ratio: null, binding: true },
          // A stock balance: inflow 450 = outflow 450 (the solver row reads −300 = −300).
          {
            ...row,
            row_index: 1,
            key: ['January'],
            activity: -300,
            rhs: -300,
            sense: '==',
            left: 450,
            right: 450,
            ratio: null,
            binding: true,
          },
        ]}
        colors={constraintColors(['supply_limit'])}
        variableInfo={new Map()}
        constraintNames={new Map()}
        hoveredConstraint={null}
        onHoverConstraint={vi.fn()}
      />,
    )
    const util = screen.getByRole('region', { name: 'Constraint utilization' })
    expect(within(util).getByText('0 ≤ 0')).toBeInTheDocument()
    expect(within(util).getByText('450 = 450')).toBeInTheDocument()
    expect(within(util).queryByText('−300 = −300')).not.toBeInTheDocument()
  })
})
