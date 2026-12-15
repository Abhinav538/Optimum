import { RotateCcw } from 'lucide-react'
import { useState, type CSSProperties, type KeyboardEvent } from 'react'

import type { Tunable } from '../../api/types'
import { Button, IconButton } from '../../components/Button'
import { Card } from '../../components/Card'
import { cn } from '../../lib/cn'
import { formatNumber, formatWithUnit } from '../../lib/format'
import { useStudio } from './store'

const EMPTY: Tunable[] = []

/** What-if sliders for every constraint limit and objective coefficient. */
export function SlidersCard() {
  const tunables = useStudio((s) => s.result?.tunables ?? EMPTY)
  const overrides = useStudio((s) => s.overrides)
  const resetOverrides = useStudio((s) => s.resetOverrides)
  if (tunables.length === 0) return null

  const rhs = tunables.filter((t) => t.kind === 'rhs')
  const objective = tunables.filter((t) => t.kind === 'objective')
  const changed = Object.keys(overrides).length

  return (
    <Card
      title="What if?"
      subtitle="Drag to re-solve live"
      actions={
        changed > 0 && (
          <Button
            size="sm"
            variant="ghost"
            icon={<RotateCcw className="size-3" />}
            onClick={resetOverrides}
          >
            Reset {changed > 1 ? `all ${changed}` : ''}
          </Button>
        )
      }
    >
      <div className="grid gap-x-8 gap-y-5 md:grid-cols-2">
        {rhs.length > 0 && <SliderGroup title="Constraint limits" items={rhs} />}
        {objective.length > 0 && <SliderGroup title="Objective coefficients" items={objective} />}
      </div>
    </Card>
  )
}

function SliderGroup({ title, items }: { title: string; items: Tunable[] }) {
  return (
    <div className="min-w-0">
      <h3 className="mb-2 text-xs font-medium text-ink-2">{title}</h3>
      <ul className="max-h-[360px] space-y-3.5 overflow-y-auto pr-1">
        {items.map((t) => (
          <TunableSlider key={t.id} tunable={t} />
        ))}
      </ul>
    </div>
  )
}

function TunableSlider({ tunable: t }: { tunable: Tunable }) {
  const override = useStudio((s) => s.overrides[t.id])
  const setOverride = useStudio((s) => s.setOverride)
  const resetOverride = useStudio((s) => s.resetOverride)
  const hoverTunable = useStudio((s) => s.hoverTunable)
  const hoverConstraint = useStudio((s) => s.hoverConstraint)
  const hovered = useStudio((s) => s.hover.constraintId)
  const [editing, setEditing] = useState<string | null>(null)

  const value = override ?? t.value
  const min = Math.min(t.min, value)
  const max = Math.max(t.max, value)
  const span = max - min || 1
  const fill = ((value - min) / span) * 100
  const originalAt = ((t.original - min) / span) * 100
  const changed = Math.abs(value - t.original) > 1e-12
  const linked = hovered !== null && t.constraint_ids.includes(hovered)
  const formatted = formatWithUnit(value, t.unit)

  const enter = () => {
    hoverTunable(t.id)
    hoverConstraint(t.constraint_ids[0] ?? null)
  }
  const leave = () => {
    hoverTunable(null)
    hoverConstraint(null)
  }

  const commit = () => {
    if (editing === null) return
    const parsed = Number(editing.replace(/[,$\s]/g, ''))
    if (editing.trim() !== '' && Number.isFinite(parsed)) {
      setOverride(t.id, t.integer ? Math.round(parsed) : parsed)
    }
    setEditing(null)
  }
  const onEditKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') commit()
    if (e.key === 'Escape') setEditing(null)
  }

  return (
    <li
      onPointerEnter={enter}
      onPointerLeave={leave}
      onFocus={enter}
      onBlur={leave}
      className={cn('rounded-md transition-colors', linked && 'bg-white/[0.03]')}
    >
      <div className="flex items-start justify-between gap-2">
        <label
          htmlFor={`slider-${t.id}`}
          className="line-clamp-2 min-w-0 pt-1 text-xs leading-snug text-ink"
          title={t.label}
        >
          {t.label}
        </label>
        <div className="flex max-w-[62%] shrink-0 items-center gap-0.5">
          {editing !== null ? (
            <input
              autoFocus
              aria-label={`${t.label} value`}
              value={editing}
              onChange={(e) => setEditing(e.target.value)}
              onBlur={commit}
              onKeyDown={onEditKey}
              inputMode="decimal"
              className="h-6 w-24 rounded border border-accent/50 bg-sunken px-1.5 text-right font-mono text-xs text-ink tabular-nums focus:outline-none"
            />
          ) : (
            <button
              type="button"
              onClick={() => setEditing(formatNumber(value).replace(/,/g, '').replace('−', '-'))}
              title="Click to type an exact value"
              className={cn(
                'h-6 min-w-0 truncate rounded px-1.5 text-xs font-medium whitespace-nowrap tabular-nums transition-colors hover:bg-white/[0.06]',
                changed ? 'text-accent-strong' : 'text-ink',
              )}
            >
              {formatted}
            </button>
          )}
          <IconButton
            label={`Reset to ${formatWithUnit(t.original, t.unit)}`}
            onClick={() => resetOverride(t.id)}
            className={cn('size-6', !changed && 'invisible')}
          >
            <RotateCcw className="size-3" />
          </IconButton>
        </div>
      </div>
      <div className="relative mt-1">
        <input
          id={`slider-${t.id}`}
          type="range"
          className="range"
          min={min}
          max={max}
          step={t.step}
          value={value}
          aria-valuetext={formatted}
          onChange={(e) => setOverride(t.id, Number(e.target.value))}
          style={{ '--fill': `${fill}%` } as CSSProperties}
        />
        {changed && (
          <span
            aria-hidden
            title={`Original: ${formatWithUnit(t.original, t.unit)}`}
            className="pointer-events-none absolute top-1/2 h-2.5 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-ink-2"
            style={{ left: `calc(7px + (100% - 14px) * ${originalAt / 100})` }}
          />
        )}
      </div>
      <div className="flex justify-between text-[10px] text-ink-3 tabular-nums">
        <span>{formatNumber(min)}</span>
        <span>{formatNumber(max)}</span>
      </div>
    </li>
  )
}
