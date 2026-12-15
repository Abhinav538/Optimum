import { ChartScatter, LoaderCircle, MessageCircleQuestion, Scan } from 'lucide-react'
import { useMemo, useState } from 'react'

import type { PlotPayload, Region2D, SolutionPayload } from '../../api/types'
import { Badge } from '../../components/Badge'
import { Button, IconButton } from '../../components/Button'
import { Card } from '../../components/Card'
import { EmptyState } from '../../components/EmptyState'
import { Select } from '../../components/Select'
import { Skeleton } from '../../components/Skeleton'
import { cn } from '../../lib/cn'
import { formatLinear, formatNumber, formatWithUnit, pluralize } from '../../lib/format'
import { ACCENT, INK_2, INK_3, SERIES_OVERFLOW } from '../../lib/palette'
import {
  useActiveIr,
  useConstraintColors,
  useNeededInputs,
  useOnlyMissingInputs,
} from '../studio/hooks'
import { useStudio } from '../studio/store'
import { BarsView } from './BarsView'
import { RegionPlot } from './RegionPlot'

export function PlotCard() {
  const result = useStudio((s) => s.result)
  const phase = useStudio((s) => s.phase)
  const resolving = useStudio((s) => s.resolving)
  const hovered = useStudio((s) => s.hover.constraintId)
  const hoverConstraint = useStudio((s) => s.hoverConstraint)
  const fitView = useStudio((s) => s.fitView)
  const colors = useConstraintColors()
  const needed = useNeededInputs()
  const onlyMissing = useOnlyMissingInputs()

  const plot = result?.plot ?? null
  const solution = result?.solution ?? null
  const region = plot?.region ?? null
  const title = plot?.kind === 'bars' ? 'Solution' : 'Feasible region'

  const actions = (
    <>
      {resolving && result && (
        <LoaderCircle className="mr-1 size-3.5 animate-spin text-ink-3" aria-label="Re-solving" />
      )}
      {region?.region === 'unbounded' && <Badge tone="serious">Region unbounded</Badge>}
      {region && (
        <IconButton label="Fit view to the region" onClick={fitView}>
          <Scan className="size-3.5" />
        </IconButton>
      )}
    </>
  )

  if (!result) {
    return (
      <Card title={title} actions={actions}>
        {phase === 'idle' ? (
          <EmptyState icon={<ChartScatter className="size-6" />} title="Nothing to plot yet">
            Describe a problem or pick an example. Two-variable models get an interactive
            feasible-region plot; larger ones get value and utilization charts.
          </EmptyState>
        ) : (
          <Skeleton className="h-[380px] w-full" />
        )}
      </Card>
    )
  }

  if ((!plot || !solution) && onlyMissing) {
    return (
      <Card title={title} actions={actions}>
        <EmptyState
          icon={<MessageCircleQuestion className="size-6" />}
          title={`Waiting for ${pluralize(needed.length, 'number')}`}
        >
          Fill in the missing information above. The model is solved and plotted as soon as every
          number is known.
        </EmptyState>
      </Card>
    )
  }

  if (!plot || !solution) {
    return (
      <Card title={title} actions={actions}>
        <EmptyState title="No plot for this model" tone="critical">
          {result.validation.ok
            ? 'The solver did not return a result.'
            : 'Fix the validation errors listed under Checks and the plot will appear.'}
        </EmptyState>
      </Card>
    )
  }

  return (
    <Card
      title={title}
      subtitle={plot.kind === 'bars' ? `${plot.variables.length} variables` : undefined}
      actions={actions}
    >
      {plot.kind === 'region' && region ? (
        <>
          <Legend
            region={region}
            solution={solution}
            colors={colors}
            hovered={hovered}
            onHover={hoverConstraint}
          />
          <RegionPlot
            region={region}
            colors={colors}
            hoveredConstraint={hovered}
            onHoverConstraint={hoverConstraint}
            objectiveUnit={solution.objective_unit}
          />
        </>
      ) : (
        <BarsSection
          plot={plot}
          solution={solution}
          colors={colors}
          hovered={hovered}
          onHover={hoverConstraint}
        />
      )}
    </Card>
  )
}

function Legend({
  region,
  solution,
  colors,
  hovered,
  onHover,
}: {
  region: Region2D
  solution: SolutionPayload
  colors: ReadonlyMap<string, string>
  hovered: string | null
  onHover(id: string | null): void
}) {
  const names = [region.x.label, region.y.label]
  const constraintLines = region.lines.filter((l) => l.kind === 'constraint')
  const bounds = region.lines.filter((l) => l.kind === 'bound')
  return (
    <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1.5 text-xs" aria-label="Legend">
      {constraintLines.map((l, i) => {
        const id = l.constraint_id
        const color = (id && colors.get(id)) || SERIES_OVERFLOW
        return (
          <li
            key={`${l.row_index ?? i}`}
            onPointerEnter={() => onHover(id)}
            onPointerLeave={() => onHover(null)}
            className={cn(
              'flex cursor-default items-center gap-1.5 transition-opacity',
              hovered && hovered !== id && 'opacity-40',
              !l.segment && 'opacity-60',
            )}
            title={l.segment ? undefined : 'Outside the visible window'}
          >
            <span className="h-0.5 w-3.5 rounded-full" style={{ background: color }} />
            <span className="text-ink">{l.label}</span>
            <span className="font-mono text-2xs text-ink-3">
              {formatLinear(l.a, names, l.sense, l.b)}
            </span>
          </li>
        )
      })}
      {bounds.map((l, i) => (
        <li key={`b${i}`} className="flex items-center gap-1.5">
          <svg width="14" height="4" aria-hidden>
            <line
              x1="0"
              x2="14"
              y1="2"
              y2="2"
              stroke={INK_3}
              strokeWidth="1.5"
              strokeDasharray="3 2"
            />
          </svg>
          <span className="text-ink-2">{l.label}</span>
        </li>
      ))}
      {region.objective.value !== null && (
        <li className="flex items-center gap-1.5">
          <svg width="16" height="4" aria-hidden>
            <line
              x1="0"
              x2="16"
              y1="2"
              y2="2"
              stroke={INK_2}
              strokeWidth="1.5"
              strokeDasharray="4 3"
            />
          </svg>
          <span className="text-ink-2">
            Objective at optimum ({formatWithUnit(region.objective.value, solution.objective_unit)})
          </span>
        </li>
      )}
      {region.optimum && (
        <li className="flex items-center gap-1.5">
          <span
            className="size-2.5 rounded-full ring-2 ring-surface"
            style={{ background: ACCENT }}
          />
          <span className="text-ink-2">Optimum</span>
        </li>
      )}
      {region.region !== 'empty' && (
        <li className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-sm" style={{ background: ACCENT, opacity: 0.35 }} />
          <span className="text-ink-2">Feasible region</span>
        </li>
      )}
      {region.lattice && (
        <li className="flex items-center gap-1.5">
          <span className="size-1 rounded-full bg-ink-2/70" />
          <span className="text-ink-2">Integer points</span>
        </li>
      )}
    </ul>
  )
}

function BarsSection({
  plot,
  solution,
  colors,
  hovered,
  onHover,
}: {
  plot: PlotPayload
  solution: SolutionPayload
  colors: ReadonlyMap<string, string>
  hovered: string | null
  onHover(id: string | null): void
}) {
  const plotAxes = useStudio((s) => s.plotAxes)
  const setPlotAxes = useStudio((s) => s.setPlotAxes)
  const ir = useActiveIr()
  const variableInfo = useMemo(
    () =>
      new Map((ir?.variables ?? []).map((v) => [v.name, { label: v.label, unit: v.unit ?? null }])),
    [ir],
  )
  const constraintNames = useMemo(
    () => new Map((ir?.constraints ?? []).map((c) => [c.id, c.name])),
    [ir],
  )
  // A half-picked pair stays local; the store only ever holds a complete, distinct pair.
  const [draft, setDraft] = useState<[string, string]>(['', ''])
  const options = plot.axes_options.map((o) => ({
    value: o.label,
    label: `${o.title} (${o.label})`,
  }))
  const [ax, ay] = plotAxes ?? draft
  const pick = (which: 0 | 1, value: string) => {
    const next: [string, string] = which === 0 ? [value, ay] : [ax, value]
    if (next[0] && next[1] && next[0] !== next[1]) {
      setDraft(['', ''])
      setPlotAxes(next)
    } else {
      setDraft(next)
      if (plotAxes) setPlotAxes(null)
    }
  }
  const slice = plot.region

  return (
    <div className="space-y-5">
      <BarsView
        variables={plot.variables}
        utilization={plot.utilization}
        colors={colors}
        variableInfo={variableInfo}
        constraintNames={constraintNames}
        hoveredConstraint={hovered}
        onHoverConstraint={onHover}
      />
      <section aria-label="Two-variable slice" className="border-t border-line pt-4">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="mr-1 text-xs font-medium text-ink-2">2D slice</h3>
          <Select
            aria-label="Horizontal axis variable"
            value={ax}
            onChange={(e) => pick(0, e.target.value)}
            options={[{ value: '', label: 'x-axis…' }, ...options]}
            className="max-w-56"
          />
          <span className="text-ink-3">×</span>
          <Select
            aria-label="Vertical axis variable"
            value={ay}
            onChange={(e) => pick(1, e.target.value)}
            options={[{ value: '', label: 'y-axis…' }, ...options]}
            className="max-w-56"
          />
          {plotAxes && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setDraft(['', ''])
                setPlotAxes(null)
              }}
            >
              Clear
            </Button>
          )}
        </div>
        {slice ? (
          <div className="mt-3">
            {slice.fixed.length > 0 && (
              <p className="mb-2 text-2xs leading-relaxed text-ink-3">
                Other variables fixed at their optimal values:{' '}
                {slice.fixed
                  .slice(0, 8)
                  .map((f) => `${f.label} = ${formatNumber(f.value)}`)
                  .join(', ')}
                {slice.fixed.length > 8 ? `, … (${slice.fixed.length - 8} more)` : ''}
              </p>
            )}
            <RegionPlot
              region={slice}
              colors={colors}
              hoveredConstraint={hovered}
              onHoverConstraint={onHover}
              objectiveUnit={solution.objective_unit}
            />
          </div>
        ) : (
          <p className="mt-2 text-2xs text-ink-3">
            Pick two variables to see the feasible region in their plane, with every other variable
            held at its optimal value.
          </p>
        )}
      </section>
    </div>
  )
}
