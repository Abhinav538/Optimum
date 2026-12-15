import { ArrowDown, ArrowUp, Wand2 } from 'lucide-react'
import type { ReactNode } from 'react'

import type { Diagnosis, Fix, Tunable } from '../../api/types'
import { Badge } from '../../components/Badge'
import { Button } from '../../components/Button'
import { cn } from '../../lib/cn'
import { formatNumber, formatPercent } from '../../lib/format'
import { SERIES_OVERFLOW } from '../../lib/palette'
import { useConstraintColors, useHoverLink } from '../studio/hooks'
import { useStudio } from '../studio/store'

const NO_TUNABLES: Tunable[] = []

/** Why an infeasible or unbounded model has no optimum, and what would fix it. */
export function DiagnosisPanel({ diagnosis }: { diagnosis: Diagnosis }) {
  const tunables = useStudio((s) => s.result?.tunables ?? NO_TUNABLES)
  const setOverride = useStudio((s) => s.setOverride)
  const busy = useStudio((s) => s.resolving)
  const sliders = new Set(tunables.map((t) => t.id))
  const applicable = (fix: Fix) => fix.tunable_id !== null && sliders.has(fix.tunable_id)
  const apply = (fixes: Fix[]) => {
    for (const fix of fixes) if (applicable(fix)) setOverride(fix.tunable_id!, fix.required)
  }

  return (
    <div className="space-y-4" data-testid="diagnosis">
      <p className="text-xs leading-relaxed text-ink-2">{diagnosis.summary}</p>

      {diagnosis.conflict.length > 0 && (
        <Section title="Conflicting constraints">
          <ConflictList diagnosis={diagnosis} />
          {!diagnosis.conflict_complete && (
            <p className="mt-1.5 text-2xs text-ink-3">
              The search for the smallest conflicting set stopped early; it may include extras.
            </p>
          )}
        </Section>
      )}

      {diagnosis.fixes.length > 0 && (
        <Section title={diagnosis.fixes.length > 1 ? 'Any one of these fixes it' : 'This fixes it'}>
          <ul className="space-y-1.5">
            {diagnosis.fixes.map((fix, i) => (
              <FixRow
                key={fix.index}
                fix={fix}
                smallest={i === 0 && diagnosis.fixes.length > 1}
                onApply={applicable(fix) ? () => apply([fix]) : undefined}
                busy={busy}
              />
            ))}
          </ul>
        </Section>
      )}

      {diagnosis.combined_fix.length > 0 && (
        <Section title="These fix it together">
          <ul className="space-y-1.5">
            {diagnosis.combined_fix.map((fix) => (
              <FixRow key={fix.index} fix={fix} busy={busy} />
            ))}
          </ul>
          {diagnosis.combined_fix.every(applicable) && (
            <Button
              size="sm"
              className="mt-2"
              icon={<Wand2 className="size-3.5" />}
              disabled={busy}
              onClick={() => apply(diagnosis.combined_fix)}
            >
              Apply all
            </Button>
          )}
        </Section>
      )}

      {diagnosis.ray.length > 0 && (
        <Section title="Direction of unlimited improvement">
          <ul className="space-y-1">
            {diagnosis.ray.map((step) => (
              <li key={step.index} className="flex items-center gap-2 text-xs">
                {step.step > 0 ? (
                  <ArrowUp className="size-3.5 text-ink-3" aria-label="increases" />
                ) : (
                  <ArrowDown className="size-3.5 text-ink-3" aria-label="decreases" />
                )}
                <span className="text-ink">{step.title}</span>
                <span className="ml-auto text-ink-3 tabular-nums">
                  {formatNumber(Math.abs(step.step))} per step
                </span>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {diagnosis.notes.map((note, i) => (
        <p key={i} className="text-2xs leading-relaxed text-ink-3">
          {note}
        </p>
      ))}
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="mb-1.5 text-2xs font-semibold tracking-[0.06em] text-ink-3 uppercase">
        {title}
      </h3>
      {children}
    </section>
  )
}

function ConflictList({ diagnosis }: { diagnosis: Diagnosis }) {
  const colors = useConstraintColors()
  const hovered = useStudio((s) => s.hover.constraintId)
  const link = useHoverLink()
  return (
    <ul className="-mx-2 space-y-0.5">
      {diagnosis.conflict.map((row) => (
        <li
          key={row.index}
          {...link(row.id)}
          className={cn(
            'flex items-baseline gap-2 rounded-lg px-2 py-1.5 transition-colors',
            hovered === row.id ? 'bg-white/[0.05]' : 'hover:bg-white/[0.03]',
          )}
        >
          <span
            className="h-0.5 w-3 shrink-0 translate-y-[-3px] rounded-full"
            style={{ background: colors.get(row.id) ?? SERIES_OVERFLOW }}
            aria-hidden
          />
          <span className="min-w-0 flex-1 truncate text-[13px] text-ink" title={row.label}>
            {row.title}
          </span>
          <span className="shrink-0 font-mono text-2xs text-ink-2">{row.expression}</span>
        </li>
      ))}
    </ul>
  )
}

function FixRow({
  fix,
  smallest = false,
  onApply,
  busy,
}: {
  fix: Fix
  smallest?: boolean
  onApply?: () => void
  busy: boolean
}) {
  const link = useHoverLink()
  return (
    <li
      {...link(fix.id)}
      className={cn(
        'flex items-center gap-3 rounded-lg border px-3 py-2',
        smallest ? 'border-accent/35 bg-accent-soft/40' : 'border-line bg-sunken',
      )}
    >
      <div className="min-w-0 flex-1 text-xs leading-relaxed">
        <p className="text-ink">{fix.text}</p>
        {(smallest || fix.relative !== null) && (
          <p className="mt-0.5 flex items-center gap-2 text-2xs text-ink-3">
            {smallest && <Badge tone="accent">Smallest change</Badge>}
            {fix.relative !== null && (
              <span title="Size of the change relative to the current value">
                {formatPercent(fix.relative)} change
              </span>
            )}
          </p>
        )}
      </div>
      {onApply && (
        <Button size="sm" onClick={onApply} disabled={busy} title="Move the slider to this value">
          Apply
        </Button>
      )}
    </li>
  )
}
