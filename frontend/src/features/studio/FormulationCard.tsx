import { Copy } from 'lucide-react'

import type { FormulationSource } from '../../api/types'
import { Badge } from '../../components/Badge'
import { IconButton } from '../../components/Button'
import { Card } from '../../components/Card'
import { SkeletonLines } from '../../components/Skeleton'
import { Tex } from '../../components/Tex'
import { copyText } from '../../components/toast'
import { cn } from '../../lib/cn'
import { SERIES_OVERFLOW } from '../../lib/palette'
import { useActiveIr, useConstraintColors, useHoverLink } from './hooks'
import { describeSource, sourceLabel } from './source'
import { useStudio } from './store'

function SourceBadge({ source }: { source: FormulationSource | null }) {
  if (!source) return null
  return (
    <Badge tone={source.kind === 'gold' ? 'neutral' : 'accent'} title={describeSource(source)}>
      {sourceLabel(source)}
    </Badge>
  )
}

/**
 * One formula with its label. The label sits on the right when both fit and wraps under the
 * formula when they don't; formulas wider than the card scroll horizontally.
 */
function MathRow({ math, label, large }: { math: string; label?: string; large?: boolean }) {
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 py-0.5">
      <div className="max-w-full overflow-x-auto overflow-y-hidden pb-0.5">
        <Tex math={math} className={cn('text-ink', large && 'tex-lg')} />
      </div>
      {label && (
        <span className="ml-auto max-w-full truncate text-2xs text-ink-3" title={label}>
          {label}
        </span>
      )}
    </div>
  )
}

export function FormulationCard() {
  const latex = useStudio((s) => s.result?.latex ?? null)
  const phase = useStudio((s) => s.phase)
  const source = useStudio((s) => s.source)
  const hovered = useStudio((s) => s.hover.constraintId)
  const link = useHoverLink()
  const colors = useConstraintColors()
  const ir = useActiveIr()

  const actions = (
    <>
      <SourceBadge source={source} />
      <IconButton
        label="Copy LaTeX"
        disabled={!latex}
        onClick={() => latex && void copyText(latex.document, 'LaTeX')}
      >
        <Copy className="size-3.5" />
      </IconButton>
    </>
  )

  if (!latex) {
    return (
      <Card title="Formulation" actions={actions}>
        {phase === 'idle' ? (
          <p className="text-xs leading-relaxed text-ink-3">
            The math model appears here: objective, constraints and variable domains, each
            constraint traceable to the sentence it came from.
          </p>
        ) : (
          <SkeletonLines lines={4} />
        )}
      </Card>
    )
  }

  const objective = latex.rows.filter((r) => r.kind === 'objective')
  const constraints = latex.rows.filter((r) => r.kind === 'constraint')
  const domains = latex.rows.filter((r) => r.kind === 'domain')
  const legend = latex.rows.filter((r) => r.kind === 'legend')

  return (
    <Card title="Formulation" subtitle={ir?.name} actions={actions}>
      {ir?.summary && <p className="mb-3 text-xs leading-relaxed text-ink-2">{ir.summary}</p>}
      <div className="space-y-0.5 overflow-x-auto pb-1" data-testid="formulation">
        {objective.map((r, i) => (
          <MathRow key={`o${i}`} math={r.math} label={r.label} large />
        ))}
        {constraints.length > 0 && (
          <div className="pt-1.5 pb-0.5 text-2xs font-medium tracking-wide text-ink-3 uppercase">
            subject to
          </div>
        )}
        {constraints.map((r, i) => {
          const color = (r.id && colors.get(r.id)) || SERIES_OVERFLOW
          const hot = r.id !== null && r.id === hovered
          return (
            <div
              key={r.id ?? `c${i}`}
              {...link(r.id)}
              className={cn(
                '-mx-2 flex items-start gap-2.5 rounded-md px-2 py-1 transition-colors',
                hot ? 'bg-white/[0.05]' : 'hover:bg-white/[0.03]',
              )}
            >
              <span
                className="mt-1.5 h-3.5 w-0.5 shrink-0 rounded-full"
                style={{ background: color }}
                aria-hidden
              />
              <MathRow math={r.math} label={r.label} />
            </div>
          )
        })}
        {domains.map((r, i) => (
          <div key={`d${i}`} className="flex items-center gap-2.5 py-1 pl-3">
            <Tex math={r.math} className="text-ink-2" />
          </div>
        ))}
        {legend.length > 0 && (
          <div className="mt-2 space-y-1 border-t border-line pt-2">
            <div className="text-2xs font-medium tracking-wide text-ink-3 uppercase">where</div>
            {legend.map((r, i) => (
              <div key={`l${i}`} className="flex items-baseline justify-between gap-3 text-xs">
                <Tex math={r.math} className="text-ink-2" />
                {r.label && <span className="truncate text-2xs text-ink-3">{r.label}</span>}
              </div>
            ))}
          </div>
        )}
      </div>
    </Card>
  )
}
