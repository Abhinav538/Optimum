import { CircleCheck, CircleX, Clock, TriangleAlert } from 'lucide-react'
import { useState } from 'react'

import type { Diagnosis, SolutionPayload, SolveStatus } from '../../api/types'
import { Badge, type Tone } from '../../components/Badge'
import { Button } from '../../components/Button'
import { Card } from '../../components/Card'
import { Skeleton } from '../../components/Skeleton'
import {
  formatDuration,
  formatGap,
  formatWithUnit,
  objectiveTitle,
  pluralize,
} from '../../lib/format'
import { groupItems } from '../../lib/group'
import { DiagnosisPanel } from '../analysis/DiagnosisPanel'
import { ExplainBlock } from '../analysis/ExplainBlock'
import { useActiveIr, useNeededInputs, useOnlyMissingInputs } from './hooks'
import { useStudio } from './store'

const STATUS: Record<SolveStatus, { label: string; tone: Tone; icon: typeof CircleCheck }> = {
  optimal: { label: 'Optimal', tone: 'good', icon: CircleCheck },
  feasible: { label: 'Feasible (stopped early)', tone: 'warning', icon: Clock },
  infeasible: { label: 'Infeasible', tone: 'critical', icon: CircleX },
  unbounded: { label: 'Unbounded', tone: 'serious', icon: TriangleAlert },
  infeasible_or_unbounded: {
    label: 'Infeasible or unbounded',
    tone: 'serious',
    icon: TriangleAlert,
  },
  time_limit: { label: 'Time limit', tone: 'warning', icon: Clock },
  error: { label: 'Solver error', tone: 'critical', icon: CircleX },
}

export function StatusBadge({ status }: { status: SolveStatus }) {
  const s = STATUS[status]
  const Icon = s.icon
  return (
    <Badge tone={s.tone} icon={<Icon className="size-3" />}>
      {s.label}
    </Badge>
  )
}

const CARD_LIMIT = 4

export function ResultsCard() {
  const result = useStudio((s) => s.result)
  const phase = useStudio((s) => s.phase)
  const needed = useNeededInputs()
  const onlyMissing = useOnlyMissingInputs()
  const setSolver = useStudio((s) => s.setSolver)
  const solution = result?.solution ?? null
  const solverIssue = result?.validation.issues.find((i) => i.code === 'SOLVER_UNAVAILABLE')

  if (!result) {
    return (
      <Card title="Result">
        {phase === 'idle' ? (
          <p className="text-xs text-ink-3">The optimal plan and objective value appear here.</p>
        ) : (
          <div className="space-y-3">
            <Skeleton className="h-4 w-1/3" />
            <Skeleton className="h-9 w-1/2" />
            <div className="grid grid-cols-2 gap-2">
              <Skeleton className="h-16" />
              <Skeleton className="h-16" />
            </div>
          </div>
        )}
      </Card>
    )
  }

  if (!solution && onlyMissing) {
    return (
      <Card title="Result" actions={<Badge tone="accent">Waiting for input</Badge>}>
        <p className="text-xs leading-relaxed text-ink-2">
          The model is complete except for {pluralize(needed.length, 'number')} the description
          doesn&apos;t give. Enter {needed.length === 1 ? 'it' : 'them'} under{' '}
          <em>Missing information</em> and the model solves right away.
        </p>
      </Card>
    )
  }

  if (!solution && solverIssue) {
    return (
      <Card title="Result" actions={<Badge tone="warning">Not solved</Badge>}>
        <p className="text-xs leading-relaxed text-ink-2">{solverIssue.message}.</p>
        <Button size="sm" className="mt-3" onClick={() => setSolver('auto')}>
          Use Auto
        </Button>
      </Card>
    )
  }

  if (!solution) {
    return (
      <Card title="Result" actions={<Badge tone="critical">Not solved</Badge>}>
        <p className="text-xs leading-relaxed text-ink-2">
          The model has validation errors, so it was not sent to a solver. See <em>Checks</em> for
          what to fix.
        </p>
      </Card>
    )
  }

  return (
    <Card title="Result" actions={<StatusBadge status={solution.status} />}>
      <SolutionBody solution={solution} diagnosis={result.diagnosis} />
      <ExplainBlock />
      <SolverFooter solution={solution} />
    </Card>
  )
}

function SolutionBody({
  solution,
  diagnosis,
}: {
  solution: SolutionPayload
  diagnosis: Diagnosis | null
}) {
  const [showZeros, setShowZeros] = useState(false)
  const ir = useActiveIr()
  const labels = new Map((ir?.variables ?? []).map((v) => [v.name, v.label]))
  const hasValues = solution.objective !== null
  if (!hasValues) {
    if (diagnosis) return <DiagnosisPanel diagnosis={diagnosis} />
    return (
      <div className="rounded-lg border border-line bg-sunken px-3.5 py-3 text-xs leading-relaxed text-ink-2">
        {solution.status_message}
      </div>
    )
  }
  const optimal = solution.status === 'optimal'
  const vars = solution.variables
  const nonzero = vars.filter((v) => v.value !== null && Math.abs(v.value) > 1e-9)
  const listed = showZeros ? vars : nonzero
  const groups = groupItems(
    listed,
    (v) => (v.key.length ? v.name : null),
    (name) => labels.get(name) ?? name,
  )

  return (
    <div className="space-y-3">
      <div data-testid="objective-value">
        <div className="text-xs text-ink-2">
          {optimal
            ? objectiveTitle(solution.objective_name, solution.sense)
            : `Best ${solution.objective_name.toLowerCase()} found`}
        </div>
        <div className="mt-0.5 text-[32px] leading-tight font-semibold tracking-tight text-ink tabular-nums">
          {formatWithUnit(solution.objective, solution.objective_unit)}
        </div>
      </div>

      {vars.length <= CARD_LIMIT ? (
        <div className="grid grid-cols-2 gap-2">
          {vars.map((v) => (
            <div key={v.label} className="rounded-lg border border-line bg-sunken px-3 py-2.5">
              <div className="truncate text-2xs text-ink-3" title={`${v.title} (${v.label})`}>
                {optimal ? 'Optimal ' : ''}
                {v.title}
              </div>
              <div className="mt-0.5 text-lg font-semibold text-ink tabular-nums">
                {formatWithUnit(v.value, v.unit)}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div>
          <div className="mb-1.5 flex items-center justify-between text-2xs text-ink-3">
            <span>
              {nonzero.length} of {vars.length} variables non-zero
            </span>
            {nonzero.length < vars.length && (
              <button
                type="button"
                className="hover:text-ink-2"
                onClick={() => setShowZeros(!showZeros)}
              >
                {showZeros ? 'Hide zeros' : 'Show all'}
              </button>
            )}
          </div>
          <div className="max-h-72 overflow-y-auto rounded-lg border border-line">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-raised text-left text-2xs text-ink-3">
                <tr>
                  <th className="px-2.5 py-1.5 font-medium">Variable</th>
                  <th className="px-2.5 py-1.5 text-right font-medium">Value</th>
                </tr>
              </thead>
              {groups.map((g) => (
                <tbody
                  key={g.id}
                  className="divide-y divide-line border-t border-line first:border-t-0"
                >
                  {g.title && (
                    <tr>
                      <th
                        colSpan={2}
                        scope="rowgroup"
                        className="bg-white/[0.02] px-2.5 py-1 text-left text-2xs font-medium text-ink-3"
                      >
                        {g.title}
                      </th>
                    </tr>
                  )}
                  {g.items.map((v) => (
                    <tr key={v.label}>
                      <td className="max-w-0 truncate px-2.5 py-1.5 text-ink-2" title={v.title}>
                        {v.key.length ? v.key.join(', ') : v.title}
                      </td>
                      <td className="px-2.5 py-1.5 text-right text-ink tabular-nums">
                        {formatWithUnit(v.value, v.unit)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              ))}
            </table>
          </div>
        </div>
      )}
    </div>
  )
}

function SolverFooter({ solution }: { solution: SolutionPayload }) {
  const stats: [string, string][] = [
    ['Solver', solution.solver_name.replace(/\s*\(via [^)]*\)/, '')],
    ['Time', formatDuration(solution.solve_time_ms)],
    ['Class', solution.problem_class],
  ]
  if (solution.problem_class !== 'LP') stats.push(['MIP gap', formatGap(solution.mip_gap)])
  return (
    <div className="mt-4 border-t border-line pt-3">
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
        {stats.map(([k, v]) => (
          <div key={k} className="flex items-baseline justify-between gap-2">
            <dt className="text-ink-3">{k}</dt>
            <dd className="truncate text-right text-ink tabular-nums" title={v}>
              {v}
            </dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-2xs leading-relaxed text-ink-3">{solution.selection_reason}</p>
      {solution.notes.length > 0 && (
        <ul className="mt-2 space-y-1 text-2xs leading-relaxed text-ink-2">
          {solution.notes.map((n, i) => (
            <li key={i}>{n}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
