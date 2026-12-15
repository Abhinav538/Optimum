import { CircleCheck, CircleHelp, Quote } from 'lucide-react'
import { useState } from 'react'

import type {
  Constraint,
  ConstraintValue,
  MissingInfo,
  ModelIR,
  NeededInput,
  Variable,
  VariableValue,
} from '../../api/types'
import { Badge } from '../../components/Badge'
import { Card } from '../../components/Card'
import { Segmented } from '../../components/Segmented'
import { SkeletonLines } from '../../components/Skeleton'
import { cn } from '../../lib/cn'
import { formatNumber, formatWithUnit } from '../../lib/format'
import { SERIES_OVERFLOW } from '../../lib/palette'
import { useActiveIr, useConstraintColors, useHoverLink, useNeededInputs } from './hooks'
import { sameKey } from './inputs'
import { useStudio } from './store'

type Tab = 'constraints' | 'variables' | 'assumptions'

export function ModelDetailsCard() {
  const ir = useActiveIr()
  const phase = useStudio((s) => s.phase)
  const [tab, setTab] = useState<Tab>('constraints')

  if (!ir) {
    return (
      <Card title="Model">
        {phase === 'idle' ? (
          <p className="text-xs text-ink-3">
            Variables, constraints and assumptions will be listed here.
          </p>
        ) : (
          <SkeletonLines lines={5} />
        )}
      </Card>
    )
  }

  const assumptions = (ir.assumptions?.length ?? 0) + (ir.missing_info?.length ?? 0)
  return (
    <Card>
      <Segmented<Tab>
        label="Model details"
        value={tab}
        onChange={setTab}
        fullWidth
        className="mb-3"
        options={[
          { value: 'constraints', label: 'Constraints', count: ir.constraints?.length ?? 0 },
          { value: 'variables', label: 'Variables', count: ir.variables.length },
          { value: 'assumptions', label: 'Assumptions', count: assumptions },
        ]}
      />
      {tab === 'constraints' && <ConstraintList ir={ir} />}
      {tab === 'variables' && <VariableList ir={ir} />}
      {tab === 'assumptions' && <AssumptionList ir={ir} />}
    </Card>
  )
}

function constraintStatus(rows: ConstraintValue[]) {
  if (rows.length === 0) return null
  const binding = rows.filter((r) => r.binding).length
  if (rows.length === 1) {
    const r = rows[0]
    if (r.binding) return <Badge tone="accent">Binding</Badge>
    if (r.slack === null) return null
    return (
      <Badge title="Unused capacity at the optimum">Slack {formatNumber(Math.abs(r.slack))}</Badge>
    )
  }
  return (
    <Badge tone={binding ? 'accent' : 'neutral'}>
      {binding}/{rows.length} binding
    </Badge>
  )
}

function ConstraintList({ ir }: { ir: ModelIR }) {
  const colors = useConstraintColors()
  const hovered = useStudio((s) => s.hover.constraintId)
  const link = useHoverLink()
  const rows = useStudio((s) => s.result?.solution?.constraints)
  const constraints = ir.constraints ?? []
  if (constraints.length === 0)
    return <p className="text-xs text-ink-3">This model has no constraints.</p>
  return (
    <ul className="-mx-2 space-y-0.5" data-testid="constraint-list">
      {constraints.map((c: Constraint) => {
        const color = colors.get(c.id) ?? SERIES_OVERFLOW
        const own = rows?.filter((r) => r.id === c.id) ?? []
        return (
          <li
            key={c.id}
            {...link(c.id)}
            className={cn(
              'rounded-lg px-2 py-2 transition-colors',
              hovered === c.id ? 'bg-white/[0.05]' : 'hover:bg-white/[0.03]',
            )}
          >
            <div className="flex items-center gap-2">
              <span
                className="h-0.5 w-3 shrink-0 rounded-full"
                style={{ background: color }}
                aria-hidden
              />
              <span className="min-w-0 truncate text-[13px] font-medium text-ink">{c.name}</span>
              {c.forall && (
                <span
                  className="shrink-0 font-mono text-2xs text-ink-3"
                  title={`One row for each ${c.forall}`}
                >
                  ∀ {c.forall}
                </span>
              )}
              <span className="ml-auto">{constraintStatus(own)}</span>
            </div>
            {c.explanation && (
              <p className="mt-1 pl-5 text-xs leading-relaxed text-ink-2">{c.explanation}</p>
            )}
            {c.source_text && (
              <p className="mt-1 flex gap-1.5 pl-5 text-2xs leading-relaxed text-ink-3">
                <Quote className="mt-0.5 size-3 shrink-0" aria-hidden />
                <span className="italic">{c.source_text}</span>
              </p>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function domainText(v: Variable): string {
  const lb = v.lower_bound === undefined ? 0 : v.lower_bound
  const ub = v.upper_bound ?? null
  if (v.domain === 'binary') return 'binary {0, 1}'
  const kind = v.domain === 'integer' ? 'integer' : 'continuous'
  if (lb !== null && ub !== null) return `${kind}, ${formatNumber(lb)} to ${formatNumber(ub)}`
  if (lb !== null) return `${kind}, ≥ ${formatNumber(lb)}`
  if (ub !== null) return `${kind}, ≤ ${formatNumber(ub)}`
  return `${kind}, free`
}

function VariableList({ ir }: { ir: ModelIR }) {
  const values = useStudio((s) => s.result?.solution?.variables)
  const byName = new Map<string, VariableValue[]>()
  for (const v of values ?? []) byName.set(v.name, [...(byName.get(v.name) ?? []), v])
  return (
    <ul className="divide-y divide-line" data-testid="variable-list">
      {ir.variables.map((v) => {
        const instances = byName.get(v.name) ?? []
        const indexed = (v.index_sets?.length ?? 0) > 0
        const single = !indexed && instances.length === 1 ? instances[0] : null
        return (
          <li key={v.name} className="flex items-start justify-between gap-3 py-2.5">
            <div className="min-w-0">
              <div className="flex items-baseline gap-2">
                <span className="font-mono text-[13px] text-accent-strong">
                  {v.name}
                  {indexed && <span className="text-ink-3">[{v.index_sets!.join(', ')}]</span>}
                </span>
                <span className="truncate text-[13px] text-ink">{v.label}</span>
              </div>
              <div className="mt-0.5 text-2xs text-ink-3">
                {domainText(v)}
                {v.unit ? ` · ${v.unit}` : ''}
                {indexed && instances.length > 0 ? ` · ${instances.length} instances` : ''}
              </div>
            </div>
            {single && single.value !== null && (
              <span className="shrink-0 font-mono text-xs text-ink tabular-nums">
                {formatWithUnit(single.value, v.unit)}
              </span>
            )}
          </li>
        )
      })}
    </ul>
  )
}

const isPending = (m: MissingInfo, needed: NeededInput[]) =>
  needed.some((n) => n.param === m.param && (!m.key?.length || sameKey(n.key, m.key)))

/** The number the user typed in for a missing value, when there is a single one to show. */
function enteredValue(ir: ModelIR, m: MissingInfo): number | null {
  const param = ir.parameters?.find((p) => p.name === m.param)
  if (!param) return null
  if (!m.key?.length) return param.index_sets?.length ? null : (param.value ?? null)
  return param.entries?.find((e) => sameKey(e.key, m.key ?? []))?.value ?? null
}

function AssumptionList({ ir }: { ir: ModelIR }) {
  const needed = useNeededInputs()
  const assumptions = ir.assumptions ?? []
  const missing = ir.missing_info ?? []
  if (assumptions.length === 0 && missing.length === 0) {
    return (
      <p className="text-xs text-ink-3">
        No assumptions were needed: every number came from the description.
      </p>
    )
  }
  return (
    <div className="space-y-3">
      {missing.length > 0 && (
        <ul className="space-y-1.5">
          {missing.map((m, i) => {
            const pending = isPending(m, needed)
            const value = pending ? null : enteredValue(ir, m)
            const unit = ir.parameters?.find((p) => p.name === m.param)?.unit
            return (
              <li
                key={i}
                className={cn(
                  'flex gap-2 rounded-lg border px-3 py-2 text-xs',
                  pending ? 'border-warning/30 bg-warning/[0.06]' : 'border-line bg-sunken',
                )}
              >
                {pending ? (
                  <CircleHelp
                    className="mt-0.5 size-3.5 shrink-0 text-warning"
                    aria-label="Missing"
                  />
                ) : (
                  <CircleCheck
                    className="mt-0.5 size-3.5 shrink-0 text-ink-3"
                    aria-label="Entered"
                  />
                )}
                <span className={pending ? 'text-ink' : 'text-ink-2'}>
                  {m.question}{' '}
                  <span className="font-mono text-2xs text-ink-3">
                    ({m.param}
                    {m.key?.length ? `[${m.key.join(', ')}]` : ''})
                  </span>
                  {!pending && (
                    <span className="mt-0.5 block text-ink">
                      {value !== null
                        ? `You entered ${formatWithUnit(value, unit)}.`
                        : 'You entered the missing values.'}
                    </span>
                  )}
                </span>
              </li>
            )
          })}
        </ul>
      )}
      {assumptions.length > 0 && (
        <ul className="list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-ink-2 marker:text-ink-3">
          {assumptions.map((a, i) => (
            <li key={i}>{a}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
