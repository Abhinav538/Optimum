import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { constraintColors } from '../../lib/palette'
import { INFEASIBLE_RESULT, PRODUCT_MIX_RESULT } from '../../test/fixtures'
import { RegionPlot } from './RegionPlot'

const region = PRODUCT_MIX_RESULT.plot!.region!
const colors = constraintColors(['capacity', 'labor'])

describe('RegionPlot', () => {
  it('draws the reference feasible region with labelled marks', () => {
    render(
      <RegionPlot region={region} colors={colors} hoveredConstraint={null} objectiveUnit="$" />,
    )
    const svg = screen.getByRole('img')
    expect(svg).toHaveAccessibleName(
      expect.stringContaining('Optimum at (60, 40), objective $3,600.'),
    )
    expect(screen.getByTestId('feasible-region')).toBeInTheDocument()
    expect(screen.getByTestId('line-capacity')).toHaveAttribute('stroke', '#338ced')
    expect(screen.getByTestId('line-labor')).toHaveAttribute('stroke', '#e76624')
    expect(screen.getByTestId('objective-line')).toBeInTheDocument()
    expect(screen.getByTestId('objective-label')).toHaveTextContent('Z = $3,600')
    expect(screen.getByTestId('optimum-label')).toHaveTextContent('(60, 40)')
    expect(screen.getByText('Production capacity')).toBeInTheDocument()
    expect(screen.getByText('Available labor')).toBeInTheDocument()
  })

  it('emphasises the hovered constraint and dims the rest', () => {
    render(
      <RegionPlot region={region} colors={colors} hoveredConstraint="labor" objectiveUnit="$" />,
    )
    expect(screen.getByTestId('line-labor')).toHaveAttribute('stroke-width', '3')
    expect(screen.getByTestId('line-capacity')).toHaveAttribute('opacity', '0.22')
  })

  it('reports pointer hover over a constraint line', () => {
    const onHover = vi.fn()
    const { container } = render(
      <RegionPlot
        region={region}
        colors={colors}
        hoveredConstraint={null}
        onHoverConstraint={onHover}
      />,
    )
    const line = screen.getByTestId('line-capacity')
    const x = (Number(line.getAttribute('x1')) + Number(line.getAttribute('x2'))) / 2
    const y = (Number(line.getAttribute('y1')) + Number(line.getAttribute('y2'))) / 2
    const capture = container.querySelector('rect[fill="transparent"]')!
    fireEvent.pointerMove(capture, { clientX: x, clientY: y })
    expect(onHover).toHaveBeenLastCalledWith('capacity')
    fireEvent.pointerLeave(capture)
    expect(onHover).toHaveBeenLastCalledWith(null)
  })

  it('frames the conflicting lines when no point is feasible', () => {
    const empty = INFEASIBLE_RESULT.plot!.region!
    render(
      <RegionPlot
        region={empty}
        colors={constraintColors(['carpentry', 'chair_contract', 'table_contract'])}
        hoveredConstraint={null}
        objectiveUnit="$"
      />,
    )
    expect(screen.getByText('No feasible region')).toBeInTheDocument()
    expect(screen.queryByTestId('feasible-region')).not.toBeInTheDocument()
    for (const id of ['carpentry', 'chair_contract', 'table_contract']) {
      expect(screen.getByTestId(`line-${id}`)).toBeInTheDocument()
    }
  })

  it('outlines a feasible region with no area', () => {
    const point = { ...region, polygon: [[30, 25]] as [number, number][] }
    render(<RegionPlot region={point} colors={colors} hoveredConstraint={null} objectiveUnit="$" />)
    expect(screen.getByTestId('feasible-region')).toHaveAttribute('stroke-linecap', 'round')
  })
})
