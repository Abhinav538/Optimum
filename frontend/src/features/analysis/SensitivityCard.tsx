import { ChevronRight } from 'lucide-react'
import { useState, type ReactNode } from 'react'

import type { RowSensitivity, SensitivityReport, VariableSensitivity } from '../../api/types'
import { Badge } from '../../components/Badge'
import { Card } from '../../components/Card'
import { cn } from '../../lib/cn'
import { formatRange, formatRate, formatWithUnit, singularUnit } from '../../lib/format'
import { SERIES_OVERFLOW } from '../../lib/palette'
import { useConstraintColors, useHoverLink } from '../studio/hooks'
import { useStudio } from '../studio/store'

const METHOD: Record<SensitivityReport['method'], { label: string; title: string }> = {
  lp: { label: 'Exact', title: 'Linear program: exact sensitivity from the optimal basis' },
  lp_relaxation: {
    label: 'LP relaxation',
    title: 'Integer model: computed with integrality dropped',
  },
  fixed_integer: {
    label: 'Integers fixed',
    title: 'Mixed-integer model: integer decisions fixed at their optimal values',
  },
}

const LIST_LIMIT = 6

/** Shadow prices, ranging and reduced costs: what the optimum is sensitive to. */
export function SensitivityCard() {
  const report = useStudio((s) => s.result?.sensitivity ?? null)
  const objectiveName = useStudio((s) => s.result?.solution?.objective_name ?? 'the objective')
  const minimize = useStudio((s) => s.result?.solution?.sense === 'minimize')
  if (!report) return null

  const unit = report.objective_unit
  const binding = report.rows.filter((r) => r.binding)
  const slack = report.rows.filter((r) => !r.binding)
  const inPlan = report.variables.filter((v) => v.basic || v.fixed || v.value !== 0)
  const unused = report.variables.filter(
    (v) => !v.basic && !v.fixed && v.value === 0 && v.reduced_cost !== 0,
  )
  const method = METHOD[report.method]
  const what = objectiveName.toLowerCase()

  return (
    <Card
      title="Sensitivity"
      actions={
        <Badge tone={report.method === 'lp' ? 'neutral' : 'accent'} title={method.title}>
          {method.label}
        </Badge>
      }
    >
      <div className="space-y-4" data-testid="sensitivity">
        {binding.length > 0 && (
          <Section
            title={minimize ? 'Effect of one more unit' : 'What one more unit is worth'}
            hint={`Change in ${what} for each extra unit of a binding limit`}
          >
            <Limited
              items={binding}
              render={(r) => <RowLine key={r.index} row={r} unit={unit} />}
            />
          </Section>
        )}
        {slack.length > 0 && (
          <Fold
            summary={`${slack.length} ${slack.length === 1 ? 'limit has' : 'limits have'} room to spare`}
          >
            <ul className="space-y-1.5">
              {slack.map((r) => (
                <SlackLine key={r.index} row={r} />
              ))}
            </ul>
          </Fold>
        )}
        {inPlan.length > 0 && (
          <Section
            title="Objective ranges"
            hint="The plan stays optimal while each coefficient stays in its range"
          >
            <Limited
              items={inPlan}
              render={(v) => <VariableLine key={v.index} variable={v} unit={unit} />}
            />
          </Section>
        )}
        {unused.length > 0 && (
          <Fold summary={`${unused.length} not in the plan`}>
            <ul className="space-y-1.5">
              {unused.map((v) => (
                <li key={v.index} className="flex items-baseline justify-between gap-3 text-xs">
                  <span className="min-w-0 truncate text-ink-2" title={v.label}>
                    {v.title}
                  </span>
                  <span
                    className="shrink-0 text-ink-2 tabular-nums"
                    title={`Forcing one unit in changes ${what} by this much`}
                  >
                    {formatRate(v.reduced_cost, unit, v.unit)}
                  </span>
                </li>
              ))}
            </ul>
          </Fold>
        )}
        <p className="text-2xs leading-relaxed text-ink-3">
          {report.note}
          {report.truncated && ' Only the first 300 rows and variables are listed.'}
        </p>
      </div>
    </Card>
  )
}

function Section({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-xs font-medium text-ink-2">{title}</h3>
      <p className="mb-2 text-2xs text-ink-3">{hint}</p>
      {children}
    </section>
  )
}

function Fold({ summary, children }: { summary: string; children: ReactNode }) {
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs text-ink-2 select-none hover:text-ink [&::-webkit-details-marker]:hidden">
        <ChevronRight
          className="size-3.5 text-ink-3 transition-transform group-open:rotate-90"
          aria-hidden
        />
        {summary}
      </summary>
      <div className="mt-2 pl-5">{children}</div>
    </details>
  )
}

function Limited<T>({ items, render }: { items: T[]; render: (item: T) => ReactNode }) {
  const [all, setAll] = useState(false)
  const shown = all ? items : items.slice(0, LIST_LIMIT)
  return (
    <>
      <ul className="-mx-2 space-y-0.5">{shown.map(render)}</ul>
      {items.length > LIST_LIMIT && (
        <button
          type="button"
          onClick={() => setAll(!all)}
          className="mt-1 text-2xs text-ink-3 hover:text-ink-2"
        >
          {all ? 'Show fewer' : `Show all ${items.length}`}
        </button>
      )}
    </>
  )
}

function RowLine({ row, unit }: { row: RowSensitivity; unit: string | null }) {
  const colors = useConstraintColors()
  const hovered = useStudio((s) => s.hover.constraintId === row.id)
  const link = useHoverLink()
  return (
    <li
      {...link(row.id)}
      className={cn(
        'rounded-lg px-2 py-1.5 transition-colors',
        hovered ? 'bg-white/[0.05]' : 'hover:bg-white/[0.03]',
      )}
    >
      <div className="flex items-baseline gap-2">
        <span
          className="h-0.5 w-3 shrink-0 translate-y-[-3px] rounded-full"
          style={{ background: colors.get(row.id) ?? SERIES_OVERFLOW }}
          aria-hidden
        />
        <span className="min-w-0 flex-1 truncate text-[13px] text-ink" title={row.label}>
          {row.title}
        </span>
        <span className="shrink-0 text-[13px] font-medium text-ink tabular-nums">
          {formatRate(row.shadow_price, unit, row.unit)}
        </span>
      </div>
      <div className="mt-0.5 flex items-baseline justify-between gap-3 pl-5 text-2xs text-ink-3">
        <span className="min-w-0 truncate font-mono">{row.expression}</span>
        <span className="shrink-0 tabular-nums">
          for {formatRange(row.rhs_lower, row.rhs_upper, row.unit)}
        </span>
      </div>
    </li>
  )
}

function SlackLine({ row }: { row: RowSensitivity }) {
  const link = useHoverLink()
  return (
    <li {...link(row.id)} className="flex items-baseline justify-between gap-3 text-xs">
      <span className="min-w-0 truncate text-ink-2" title={row.label}>
        {row.title}
      </span>
      <span className="shrink-0 text-ink-3 tabular-nums">
        {formatWithUnit(row.slack, row.unit)} {row.sense === '>=' ? 'above' : 'unused'}
      </span>
    </li>
  )
}

function VariableLine({
  variable: v,
  unit,
}: {
  variable: VariableSensitivity
  unit: string | null
}) {
  const costUnit = unit ? (v.unit ? `${unit}/${singularUnit(v.unit)}` : unit) : null
  return (
    <li className="rounded-lg px-2 py-1.5">
      <div className="flex items-baseline justify-between gap-3">
        <span className="min-w-0 truncate text-[13px] text-ink" title={v.label}>
          {v.title}
        </span>
        <span className="shrink-0 text-[13px] text-ink tabular-nums">
          {formatWithUnit(v.cost, costUnit)}
        </span>
      </div>
      <div className="mt-0.5 text-right text-2xs text-ink-3 tabular-nums">
        {v.fixed
          ? `fixed at ${formatWithUnit(v.value, v.unit)}`
          : `optimal for ${formatRange(v.cost_lower, v.cost_upper, costUnit)}`}
      </div>
    </li>
  )
}
