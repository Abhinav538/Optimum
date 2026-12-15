import { ChevronRight, CircleAlert, CircleCheck, Info, TriangleAlert, Wrench } from 'lucide-react'

import type { Issue, Severity, ValidationReport } from '../../api/types'
import { Badge } from '../../components/Badge'
import { Card } from '../../components/Card'
import { pluralize } from '../../lib/format'
import { useStudio } from './store'

const ORDER: Record<Severity, number> = { error: 0, warning: 1, info: 2 }

const ICON: Record<Severity, { icon: typeof Info; className: string; label: string }> = {
  error: { icon: CircleAlert, className: 'text-critical-text', label: 'Error' },
  warning: { icon: TriangleAlert, className: 'text-warning', label: 'Warning' },
  info: { icon: Info, className: 'text-ink-2', label: 'Note' },
}

/** Shown elsewhere: missing numbers in their own card, a solver mismatch in the Result card. */
const ASKED_ELSEWHERE = new Set(['NEEDS_INPUT', 'SOLVER_UNAVAILABLE'])

function statsLine(report: ValidationReport): string | null {
  const s = report.stats
  if (!s) return null
  const parts = [pluralize(s.variables, 'variable'), pluralize(s.constraints, 'constraint')]
  if (s.integer_variables) parts.push(`${s.integer_variables} integer`)
  parts.push(`${s.nonzeros} nonzeros`, s.problem_class)
  return parts.join(' · ')
}

/** Deterministic validation (undefined symbols, linearity, units, unboundedness hints, ...). */
export function ChecksCard() {
  const report = useStudio((s) => s.result?.validation ?? null)
  const notes = useStudio((s) => s.notes)
  const repaired = useStudio((s) => s.repairedIssues)
  if (!report) return null

  const issues = report.issues
    .filter((i) => !ASKED_ELSEWHERE.has(i.code))
    .sort((a, b) => ORDER[a.severity] - ORDER[b.severity])
  const errors = issues.filter((i) => i.severity === 'error').length
  const warnings = issues.filter((i) => i.severity === 'warning').length
  const waiting = report.needs_input.length > 0

  const badge = errors ? (
    <Badge tone="critical">{pluralize(errors, 'error')}</Badge>
  ) : waiting ? (
    <Badge tone="accent">Needs input</Badge>
  ) : warnings ? (
    <Badge tone="warning">{pluralize(warnings, 'warning')}</Badge>
  ) : (
    <Badge tone="good" icon={<CircleCheck className="size-3" />}>
      Passed
    </Badge>
  )

  return (
    <Card title="Checks" actions={badge}>
      {issues.length === 0 ? (
        <p className="text-xs leading-relaxed text-ink-2">
          {waiting ? 'Apart from the missing numbers, every' : 'Every'} symbol is defined, every
          expression is linear and units are consistent.
        </p>
      ) : (
        <ul className="space-y-2" data-testid="issues">
          {issues.map((issue, i) => (
            <IssueRow key={`${issue.code}-${issue.path}-${i}`} issue={issue} />
          ))}
        </ul>
      )}
      {notes.length > 0 && (
        <ul className="mt-3 space-y-1.5" aria-label="Formulation notes">
          {notes.map((note, i) => (
            <li key={i} className="flex gap-2 text-xs leading-relaxed text-ink-2">
              <Info className="mt-0.5 size-3.5 shrink-0 text-ink-3" aria-hidden />
              {note}
            </li>
          ))}
        </ul>
      )}
      {repaired.length > 0 && <RepairedIssues issues={repaired} />}
      {statsLine(report) && (
        <p className="mt-3 text-2xs text-ink-3 tabular-nums">{statsLine(report)}</p>
      )}
    </Card>
  )
}

/** The validation errors the AI's first draft had, which its second attempt fixed. */
function RepairedIssues({ issues }: { issues: Issue[] }) {
  return (
    <details className="group mt-3 rounded-lg border border-line bg-sunken">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-xs text-ink-2 select-none hover:text-ink [&::-webkit-details-marker]:hidden">
        <Wrench className="size-3.5 shrink-0 text-ink-3" aria-hidden />
        <span className="min-w-0 flex-1">
          The AI&apos;s first draft failed {pluralize(issues.length, 'check')}; the validator sent
          {issues.length === 1 ? ' it' : ' them'} back and the second draft passed.
        </span>
        <ChevronRight
          className="size-3.5 shrink-0 text-ink-3 transition-transform group-open:rotate-90"
          aria-hidden
        />
      </summary>
      <ul className="space-y-2 border-t border-line px-3 py-2.5">
        {issues.map((issue, i) => (
          <li key={`${issue.code}-${i}`} className="text-xs leading-relaxed">
            <p className="text-ink-2">{issue.message}</p>
            <p className="mt-0.5 flex flex-wrap gap-x-2 font-mono text-2xs text-ink-3">
              <span>{issue.code}</span>
              {issue.path && <span>{issue.path}</span>}
            </p>
          </li>
        ))}
      </ul>
    </details>
  )
}

function IssueRow({ issue }: { issue: Issue }) {
  const meta = ICON[issue.severity]
  const Icon = meta.icon
  return (
    <li className="flex gap-2.5 rounded-lg border border-line bg-sunken px-3 py-2">
      <Icon className={`mt-0.5 size-3.5 shrink-0 ${meta.className}`} aria-label={meta.label} />
      <div className="min-w-0 text-xs leading-relaxed">
        <p className="text-ink">{issue.message}</p>
        {issue.hint && <p className="mt-0.5 text-ink-2">{issue.hint}</p>}
        <p className="mt-1 flex flex-wrap gap-x-2 font-mono text-2xs text-ink-3">
          <span>{issue.code}</span>
          {issue.path && <span>{issue.path}</span>}
        </p>
      </div>
    </li>
  )
}
