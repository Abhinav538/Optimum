import { useState } from 'react'

import type { BarItem, UtilizationItem } from '../../api/types'
import { cn } from '../../lib/cn'
import { groupItems } from '../../lib/group'
import { formatNumber, formatPercent, formatWithUnit } from '../../lib/format'
import { ACCENT, SERIES_OVERFLOW } from '../../lib/palette'

interface BarsViewProps {
  variables: BarItem[]
  utilization: UtilizationItem[]
  colors: ReadonlyMap<string, string>
  /** variable name -> human label and unit, from the IR. */
  variableInfo: ReadonlyMap<string, { label: string; unit: string | null }>
  /** constraint id -> human name, from the IR. */
  constraintNames: ReadonlyMap<string, string>
  hoveredConstraint: string | null
  onHoverConstraint(id: string | null): void
}

const MANY = 16
const RELATION: Record<string, string> = { '<=': '≤', '>=': '≥', '==': '=' }

const ROW = 'grid grid-cols-[minmax(0,13rem)_minmax(3rem,1fr)_auto] items-center gap-3'

/** Values and constraint utilisation for models with more than two variables. */
export function BarsView({
  variables,
  utilization,
  colors,
  variableInfo,
  constraintNames,
  hoveredConstraint,
  onHoverConstraint,
}: BarsViewProps) {
  const zeros = variables.filter((v) => Math.abs(v.value) < 1e-9).length
  const [hideZeros, setHideZeros] = useState(variables.length > MANY && zeros > 0)
  const shown = hideZeros ? variables.filter((v) => Math.abs(v.value) >= 1e-9) : variables
  const varGroups = groupItems(
    shown,
    (v) => (v.key.length ? v.name : null),
    (name) => variableInfo.get(name)?.label ?? name,
  )
  const rowGroups = groupItems(
    utilization,
    (u) => (u.key.length ? u.constraint_id : null),
    (id) => constraintNames.get(id) ?? id,
  )

  return (
    <div className="space-y-6">
      <section aria-label="Variable values">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-xs font-medium text-ink-2">Variable values</h3>
          {zeros > 0 && (
            <button
              type="button"
              onClick={() => setHideZeros(!hideZeros)}
              className="text-2xs text-ink-3 hover:text-ink-2"
            >
              {hideZeros ? `Show ${zeros} zero${zeros === 1 ? '' : 's'}` : 'Hide zeros'}
            </button>
          )}
        </div>
        <div className="max-h-[440px] space-y-3 overflow-y-auto pr-1">
          {varGroups.map((g) => {
            // Bars are scaled within a group: different variables may carry different units.
            const max = Math.max(1e-12, ...g.items.map((v) => Math.abs(v.value)))
            const unit = g.title ? variableInfo.get(g.id)?.unit : null
            return (
              <div key={g.id}>
                {g.title && (
                  <div className="mb-1 text-2xs font-medium text-ink-3">
                    {g.title}
                    {unit ? ` (${unit})` : ''}
                  </div>
                )}
                <ul className="space-y-1.5">
                  {g.items.map((v) => {
                    const pct = (Math.abs(v.value) / max) * 100
                    const ownUnit = variableInfo.get(v.name)?.unit ?? null
                    return (
                      <li key={v.label} className={ROW}>
                        <span
                          className="truncate text-xs text-ink-2"
                          title={`${v.title} (${v.label})`}
                        >
                          {v.key.length ? v.key.join(', ') : v.title}
                        </span>
                        <span className="relative h-2.5 rounded-r-[4px] bg-white/[0.04]">
                          <span
                            className="absolute inset-y-0 left-0 rounded-r-[4px]"
                            style={{
                              width: `${v.value === 0 ? 0 : Math.max(pct, 0.8)}%`,
                              background: ACCENT,
                            }}
                          />
                        </span>
                        <span
                          className="min-w-14 text-right text-xs text-ink tabular-nums"
                          title={formatWithUnit(v.value, ownUnit)}
                        >
                          {formatNumber(v.value)}
                        </span>
                      </li>
                    )
                  })}
                </ul>
              </div>
            )
          })}
          {shown.length === 0 && <p className="text-xs text-ink-3">All variables are zero.</p>}
        </div>
      </section>

      <section aria-label="Constraint utilization">
        <h3 className="mb-2 text-xs font-medium text-ink-2">Constraint utilization</h3>
        <div className="max-h-[440px] space-y-3 overflow-y-auto pr-1">
          {rowGroups.map((g) => (
            <div key={g.id}>
              {g.title && <div className="mb-1 text-2xs font-medium text-ink-3">{g.title}</div>}
              <ul className="space-y-1.5">
                {g.items.map((u) => {
                  const color = colors.get(u.constraint_id) ?? SERIES_OVERFLOW
                  const hot = hoveredConstraint === u.constraint_id
                  const ratio = u.ratio === null ? null : Math.max(0, Math.min(1, u.ratio))
                  return (
                    <li
                      key={u.row_index}
                      onPointerEnter={() => onHoverConstraint(u.constraint_id)}
                      onPointerLeave={() => onHoverConstraint(null)}
                      className={cn(
                        ROW,
                        'rounded transition-opacity',
                        hoveredConstraint && !hot && 'opacity-40',
                      )}
                    >
                      <span
                        className="flex min-w-0 items-center gap-1.5 text-xs text-ink-2"
                        title={u.title}
                      >
                        <span
                          className="h-0.5 w-2.5 shrink-0 rounded-full"
                          style={{ background: color }}
                        />
                        <span className="truncate">
                          {u.key.length ? u.key.join(', ') : u.title}
                        </span>
                      </span>
                      <span className="relative h-2.5 rounded-r-[4px] bg-white/[0.04]">
                        {ratio !== null && (
                          <span
                            className="absolute inset-y-0 left-0 rounded-r-[4px]"
                            style={{
                              width: `${ratio === 0 ? 0 : Math.max(ratio * 100, 0.8)}%`,
                              background: color,
                            }}
                          />
                        )}
                      </span>
                      <span className="flex min-w-24 items-center justify-end gap-1.5 text-xs tabular-nums">
                        {u.binding && (
                          <span className="rounded bg-accent-soft px-1 text-[10px] font-semibold text-accent-strong">
                            BINDING
                          </span>
                        )}
                        <span className="text-ink">
                          {ratio !== null
                            ? formatPercent(u.ratio)
                            : `${formatNumber(u.left)} ${RELATION[u.sense] ?? '='} ${formatNumber(u.right)}`}
                        </span>
                      </span>
                    </li>
                  )
                })}
              </ul>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
