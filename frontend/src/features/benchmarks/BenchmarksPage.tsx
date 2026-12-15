import {
  ArrowRight,
  ChevronRight,
  CircleCheck,
  CircleX,
  FlaskConical,
  LoaderCircle,
  Play,
  RotateCcw,
  Square,
  TriangleAlert,
} from 'lucide-react'
import { Fragment, type ReactNode, useState } from 'react'

import type { AppConfig, BenchmarkSummary } from '../../api/types'
import { Badge } from '../../components/Badge'
import { Button } from '../../components/Button'
import { EmptyState } from '../../components/EmptyState'
import { Skeleton } from '../../components/Skeleton'
import { cn } from '../../lib/cn'
import {
  capitalize,
  formatDuration,
  formatNumber,
  formatWithUnit,
  objectiveTitle,
  pluralize,
} from '../../lib/format'
import { navigate } from '../../lib/platform'
import { useStudio } from '../studio/store'
import {
  type AiRun,
  type AiSource,
  type BenchmarkSuite,
  type RunState,
  useBenchmarkSuite,
} from './useBenchmarkSuite'

const COLUMNS = 7

export function BenchmarksPage() {
  const suite = useBenchmarkSuite()
  const config = useStudio((s) => s.config)
  const openBenchmark = useStudio((s) => s.openBenchmark)
  const [expanded, setExpanded] = useState<string | null>(null)

  const openInStudio = (id: string) => {
    navigate('#/')
    void openBenchmark(id)
  }

  return (
    <div className="mx-auto max-w-6xl space-y-5 px-4 py-6 sm:px-6">
      <header className="flex items-start gap-3">
        <FlaskConical className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
        <div>
          <h1 className="text-lg font-semibold text-ink">Benchmarks</h1>
          <p className="mt-0.5 max-w-3xl text-xs leading-relaxed text-ink-2">
            Classic operations-research problems, each with a plain-English prompt, a hand-checked
            model and a known optimum. The backend solves every model as this page opens: the
            reference models check the solver path, and the AI formulations check the step from
            English to model.
          </p>
        </div>
      </header>

      {suite.loadError ? (
        <EmptyState
          tone="critical"
          icon={<TriangleAlert className="size-5 text-critical-text" />}
          title="Could not load the benchmarks"
        >
          <p>{suite.loadError}</p>
          <Button
            className="mt-3"
            size="sm"
            onClick={suite.reload}
            icon={<RotateCcw className="size-3.5" />}
          >
            Retry
          </Button>
        </EmptyState>
      ) : (
        <>
          <SummaryTiles suite={suite} config={config} />
          <BenchmarkTable
            suite={suite}
            expanded={expanded}
            onToggle={(id) => setExpanded((open) => (open === id ? null : id))}
            onOpen={openInStudio}
          />
          <GradingNotes />
        </>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------- summary

interface Tally {
  passed: number
  failed: number
  pending: number
}

function tally(rows: BenchmarkSummary[], states: Record<string, RunState>): Tally {
  const t: Tally = { passed: 0, failed: 0, pending: 0 }
  for (const b of rows) {
    const s = states[b.id]
    if (s?.phase === 'running') t.pending++
    else if (s?.phase === 'done') t[s.check.ok ? 'passed' : 'failed']++
    else if (s?.phase === 'error') t.failed++
  }
  return t
}

function SummaryTiles({ suite, config }: { suite: BenchmarkSuite; config: AppConfig | null }) {
  const rows = suite.benchmarks
  if (!rows) {
    return (
      <div className="grid gap-3 md:grid-cols-3" aria-busy>
        {[0, 1, 2].map((i) => (
          <div key={i} className="rounded-xl border border-line bg-surface px-4 py-3.5">
            <Skeleton className="h-3 w-28" />
            <Skeleton className="mt-3 h-7 w-16" />
            <Skeleton className="mt-3 h-3 w-40" />
          </div>
        ))}
      </div>
    )
  }

  const reference = tally(rows, suite.reference)
  const ai = tally(rows, suite.ai)
  const aiRows = rows.filter((b) => suite.ai[b.id] !== undefined).length
  const recordedAt = rows
    .flatMap((b) => (b.recording ? [b.recording.recorded_at] : []))
    .sort()
    .at(-1)

  return (
    <div className="grid gap-3 md:grid-cols-3">
      <Tile label="Reference models">
        <Score passed={reference.passed} total={rows.length} />
        <Outcome tally={reference} what="reach the known optimum" />
      </Tile>

      <Tile label={aiLabel(suite.aiSource)}>
        {suite.aiSource === null ? (
          <>
            <p className="text-2xl font-semibold text-ink-3">—</p>
            <p className="mt-1 text-xs text-ink-2">No recorded answers yet.</p>
          </>
        ) : (
          <>
            <Score passed={ai.passed} total={aiRows} />
            <Outcome tally={ai} what="reach the known optimum" />
          </>
        )}
        {suite.aiSource === 'recorded' && recordedAt && (
          <p className="mt-2 truncate text-2xs text-ink-3">Recorded {formatDate(recordedAt)}</p>
        )}
      </Tile>

      <Tile label="Live run">
        <LiveControl suite={suite} config={config} />
      </Tile>
    </div>
  )
}

function aiLabel(source: AiSource | null): string {
  if (source === 'live') return 'AI formulations · live'
  if (source === 'recorded') return 'AI formulations · recorded'
  return 'AI formulations'
}

function Tile({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section
      aria-label={label}
      className="min-w-0 rounded-xl border border-line bg-surface px-4 py-3.5"
    >
      <h2 className="text-2xs font-semibold tracking-[0.08em] text-ink-2 uppercase">{label}</h2>
      <div className="mt-2">{children}</div>
    </section>
  )
}

function Score({ passed, total }: { passed: number; total: number }) {
  return (
    <p className="flex items-baseline gap-1.5 tabular-nums">
      <span className="text-2xl font-semibold text-ink">{passed}</span>
      <span className="text-sm text-ink-3">/ {total}</span>
    </p>
  )
}

function Outcome({ tally: t, what }: { tally: Tally; what: string }) {
  if (t.pending > 0) {
    return (
      <p className="mt-1 flex items-center gap-1.5 text-xs text-ink-2">
        <LoaderCircle className="size-3.5 animate-spin text-accent" aria-hidden />
        {t.pending} still running
      </p>
    )
  }
  if (t.failed > 0) {
    return (
      <p className="mt-1 flex items-center gap-1.5 text-xs text-critical-text">
        <CircleX className="size-3.5" aria-hidden />
        {t.failed} failed; the rest {what}
      </p>
    )
  }
  if (t.passed === 0) return <p className="mt-1 text-xs text-ink-2">Nothing graded yet.</p>
  return (
    <p className="mt-1 flex items-center gap-1.5 text-xs text-good-text">
      <CircleCheck className="size-3.5" aria-hidden />
      All {what}
    </p>
  )
}

function LiveControl({ suite, config }: { suite: BenchmarkSuite; config: AppConfig | null }) {
  const { live } = suite
  if (live.running) {
    const current = Math.min(live.done + 1, live.total)
    return (
      <>
        <div
          role="progressbar"
          aria-label="Live run progress"
          aria-valuemin={0}
          aria-valuemax={live.total}
          aria-valuenow={live.done}
          className="mt-1 h-1.5 overflow-hidden rounded-full bg-white/[0.06]"
        >
          <div
            className="h-full rounded-full bg-accent transition-[width] duration-300"
            style={{ width: `${(live.done / Math.max(live.total, 1)) * 100}%` }}
          />
        </div>
        <div className="mt-3 flex items-center justify-between gap-3">
          <p className="text-xs text-ink-2 tabular-nums">
            Formulating {current} of {live.total}…
          </p>
          <Button size="sm" onClick={suite.cancelLive} icon={<Square className="size-3" />}>
            Cancel
          </Button>
        </div>
      </>
    )
  }
  if (config?.llm_available) {
    return (
      <>
        <p className="text-xs leading-relaxed text-ink-2">
          Formulate every prompt live, one at a time, and grade each model. Takes a few minutes and
          uses your API key.
        </p>
        <Button
          className="mt-3"
          size="sm"
          variant="primary"
          disabled={!suite.benchmarks}
          onClick={suite.runLive}
          icon={<Play className="size-3.5" />}
        >
          {live.total > 0 ? 'Run again' : 'Run all'}
        </Button>
      </>
    )
  }
  return (
    <p className="text-xs leading-relaxed text-ink-2">
      {config?.demo_mode
        ? 'Live runs are off in demo mode; the AI column grades answers recorded earlier.'
        : 'Add ANTHROPIC_API_KEY to backend/.env and restart the backend to formulate every prompt live from here.'}
    </p>
  )
}

// --------------------------------------------------------------------------------- table

interface TableProps {
  suite: BenchmarkSuite
  expanded: string | null
  onToggle(id: string): void
  onOpen(id: string): void
}

function BenchmarkTable({ suite, expanded, onToggle, onOpen }: TableProps) {
  const rows = suite.benchmarks
  const th = 'px-3 py-2.5 font-semibold'
  return (
    <div className="overflow-x-auto rounded-xl border border-line bg-surface">
      <table className="w-full min-w-[58rem] text-left text-xs" aria-busy={!rows}>
        <caption className="sr-only">
          Benchmark problems, their known optima and how each model did
        </caption>
        <thead className="border-b border-line text-2xs tracking-[0.08em] text-ink-3 uppercase">
          <tr>
            <th scope="col" className={cn(th, 'pl-4')}>
              Problem
            </th>
            <th scope="col" className={th}>
              Class
            </th>
            <th scope="col" className={cn(th, 'text-right')}>
              <abbr title="variables × constraints" className="no-underline">
                Size
              </abbr>
            </th>
            <th scope="col" className={cn(th, 'text-right')}>
              Known optimum
            </th>
            <th scope="col" className={th}>
              Reference model
            </th>
            <th scope="col" className={th}>
              {aiLabel(suite.aiSource)}
            </th>
            <th scope="col" className={th}>
              <span className="sr-only">Open</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows
            ? rows.map((b) => (
                <BenchmarkRow
                  key={b.id}
                  benchmark={b}
                  reference={suite.reference[b.id]}
                  ai={suite.ai[b.id]}
                  aiSource={suite.aiSource}
                  expanded={expanded === b.id}
                  onToggle={() => onToggle(b.id)}
                  onOpen={() => onOpen(b.id)}
                />
              ))
            : Array.from({ length: 8 }, (_, i) => <SkeletonRow key={i} />)}
        </tbody>
      </table>
    </div>
  )
}

function SkeletonRow() {
  return (
    <tr className="border-b border-line last:border-b-0">
      <td className="py-3 pr-3 pl-4">
        <Skeleton className="h-4 w-36" />
        <Skeleton className="mt-1.5 h-3 w-20" />
      </td>
      {Array.from({ length: COLUMNS - 1 }, (_, i) => (
        <td key={i} className="px-3 py-3">
          <Skeleton className="h-3.5 w-16" />
        </td>
      ))}
    </tr>
  )
}

interface RowProps {
  benchmark: BenchmarkSummary
  reference: RunState | undefined
  ai: RunState | undefined
  aiSource: AiSource | null
  expanded: boolean
  onToggle(): void
  onOpen(): void
}

function BenchmarkRow({
  benchmark: b,
  reference,
  ai,
  aiSource,
  expanded,
  onToggle,
  onOpen,
}: RowProps) {
  const detailsId = `benchmark-${b.id}-details`
  return (
    <Fragment>
      <tr
        className={cn(
          'border-b border-line align-middle transition-colors last:border-b-0 hover:bg-white/[0.02]',
          expanded && 'bg-white/[0.02]',
        )}
      >
        <th scope="row" className="py-2.5 pr-3 pl-4 text-left font-normal">
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={expanded}
            aria-controls={detailsId}
            className="group -ml-1 flex items-start gap-1.5 rounded-md px-1 py-0.5 text-left"
          >
            <ChevronRight
              aria-hidden
              className={cn(
                'mt-0.5 size-3.5 shrink-0 text-ink-3 transition-transform group-hover:text-ink-2',
                expanded && 'rotate-90',
              )}
            />
            <span className="min-w-0">
              <span className="block text-sm font-medium text-ink group-hover:text-accent-strong">
                {b.title}
              </span>
              <span className="block text-2xs text-ink-3">{b.category}</span>
            </span>
          </button>
        </th>
        <td className="px-3 py-2.5">
          {b.size ? <Badge>{b.size.problem_class}</Badge> : <span className="text-ink-3">—</span>}
        </td>
        <td className="px-3 py-2.5 text-right text-ink-2 tabular-nums">
          {b.size ? (
            <span
              title={`${pluralize(b.size.variables, 'variable')}, ${pluralize(b.size.constraints, 'constraint')}`}
            >
              {b.size.variables} × {b.size.constraints}
            </span>
          ) : (
            '—'
          )}
        </td>
        <td className="px-3 py-2.5 text-right">
          <KnownOptimum benchmark={b} />
        </td>
        <td className="px-3 py-2.5">
          <CheckCell state={reference} idle="—" />
        </td>
        <td className="px-3 py-2.5">
          <CheckCell
            state={ai}
            idle={aiSource === 'live' ? 'Not run' : b.recording ? '—' : 'Not recorded'}
          />
        </td>
        <td className="py-2.5 pr-3 pl-1 text-right">
          <Button
            size="sm"
            variant="ghost"
            onClick={onOpen}
            aria-label={`Open ${b.title} in the Studio`}
            title="Open the reference model in the Studio"
            icon={<ArrowRight className="size-3.5" />}
          >
            Open
          </Button>
        </td>
      </tr>
      {expanded && (
        <tr id={detailsId} className="border-b border-line bg-sunken/70 last:border-b-0">
          <td colSpan={COLUMNS} className="px-4 py-4 sm:pl-10">
            <BenchmarkDetails benchmark={b} reference={reference} ai={ai} aiSource={aiSource} />
          </td>
        </tr>
      )}
    </Fragment>
  )
}

function KnownOptimum({ benchmark: b }: { benchmark: BenchmarkSummary }) {
  const e = b.expected
  if (e.status !== 'optimal' || e.objective === null) {
    return <span className="text-ink-2">{capitalize(e.status)}</span>
  }
  return (
    <span className="block tabular-nums">
      <span className="block text-ink">{formatWithUnit(e.objective, e.objective_unit)}</span>
      <span className="block text-2xs text-ink-3">{objectiveTitle(e.objective_name, e.sense)}</span>
    </span>
  )
}

function CheckCell({ state, idle }: { state: RunState | undefined; idle: string }) {
  if (!state || state.phase === 'idle') return <span className="text-ink-3">{idle}</span>
  if (state.phase === 'running') {
    return (
      <span className="flex max-w-[14rem] items-center gap-1.5 text-ink-2">
        <LoaderCircle className="size-3.5 shrink-0 animate-spin text-accent" aria-hidden />
        <span className="truncate">{state.label}</span>
      </span>
    )
  }
  if (state.phase === 'error') {
    return (
      <span className="block max-w-[14rem]">
        <span className="flex items-center gap-1.5 text-warning">
          <TriangleAlert className="size-3.5 shrink-0" aria-hidden />
          Error
        </span>
        <span className="block truncate text-2xs text-ink-3" title={state.message}>
          {state.message}
        </span>
      </span>
    )
  }
  const { check } = state
  return (
    <span className="block max-w-[14rem]">
      {check.ok ? (
        <span className="flex items-center gap-1.5 text-good-text">
          <CircleCheck className="size-3.5 shrink-0" aria-hidden />
          Pass
        </span>
      ) : (
        <span className="flex items-center gap-1.5 text-critical-text">
          <CircleX className="size-3.5 shrink-0" aria-hidden />
          Fail
        </span>
      )}
      <span className="block truncate text-2xs text-ink-3" title={check.detail}>
        {check.ok && check.solve_time_ms !== null
          ? `solved in ${formatDuration(check.solve_time_ms)}`
          : check.detail}
      </span>
    </span>
  )
}

// ------------------------------------------------------------------------------- details

interface DetailsProps {
  benchmark: BenchmarkSummary
  reference: RunState | undefined
  ai: RunState | undefined
  aiSource: AiSource | null
}

function BenchmarkDetails({ benchmark: b, reference, ai, aiSource }: DetailsProps) {
  const asks = b.expected.needs_input.length
  return (
    <div className="grid gap-x-8 gap-y-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="space-y-4">
        <DetailSection title="Prompt">
          <p className="text-sm leading-relaxed text-ink">{b.prompt}</p>
        </DetailSection>
        <DetailSection title="Where the optimum comes from">
          <p className="text-xs leading-relaxed text-ink-2">
            {b.expected.reference || 'Not recorded.'}
          </p>
          {asks > 0 && (
            <p className="mt-2 text-xs leading-relaxed text-ink-2">
              The prompt leaves out {asks === 1 ? 'a number' : `${asks} numbers`} on purpose: a
              correct model asks for {asks === 1 ? 'it' : 'them'} instead of inventing{' '}
              {asks === 1 ? 'one' : 'them'}. The check then enters the value and solves.
            </p>
          )}
        </DetailSection>
      </div>
      <div className="space-y-4">
        <DetailSection title="Reference model">
          <CheckSummary state={reference} idle="Not checked yet." />
        </DetailSection>
        <DetailSection title={aiLabel(aiSource)}>
          <CheckSummary
            state={ai}
            idle={
              b.recording || aiSource === 'live'
                ? 'Not run yet.'
                : 'No answer recorded for this prompt.'
            }
          />
        </DetailSection>
      </div>
    </div>
  )
}

function DetailSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="mb-1.5 text-2xs font-semibold tracking-[0.08em] text-ink-3 uppercase">
        {title}
      </h3>
      {children}
    </section>
  )
}

function CheckSummary({ state, idle }: { state: RunState | undefined; idle: string }) {
  if (!state || state.phase === 'idle') return <p className="text-xs text-ink-3">{idle}</p>
  if (state.phase === 'running') {
    return (
      <p className="flex items-center gap-1.5 text-xs text-ink-2">
        <LoaderCircle className="size-3.5 animate-spin text-accent" aria-hidden />
        {state.label}
      </p>
    )
  }
  if (state.phase === 'error') {
    return <p className="text-xs leading-relaxed text-warning">{state.message}</p>
  }
  const { check, ai } = state
  const facts = [
    check.solver && check.solve_time_ms !== null
      ? `${check.solver}, ${formatDuration(check.solve_time_ms)}`
      : check.solver,
    ...(ai ? aiFacts(ai) : []),
  ].filter(Boolean)
  return (
    <div className="space-y-1 text-xs leading-relaxed">
      <p className={check.ok ? 'text-good-text' : 'text-critical-text'}>
        {check.ok ? 'Pass' : 'Fail'}: {check.detail}
        {check.objective !== null && !check.ok && check.status === 'optimal' && (
          <span className="text-ink-2"> (objective {formatNumber(check.objective)})</span>
        )}
      </p>
      {facts.map((fact) => (
        <p key={fact} className="text-ink-3">
          {fact}
        </p>
      ))}
    </div>
  )
}

function aiFacts(run: AiRun): string[] {
  const parts = [
    pluralize(run.attempts, 'attempt'),
    run.elapsedMs !== null ? formatDuration(run.elapsedMs) : null,
    run.outputTokens !== null ? `${formatNumber(run.outputTokens)} output tokens` : null,
  ].filter((p): p is string => Boolean(p))
  const lines = [parts.join(' · ')]
  if (run.recordedAt) lines.push(`Recorded ${formatDate(run.recordedAt)}`)
  return lines
}

function formatDate(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
}

// --------------------------------------------------------------------------------- notes

function GradingNotes() {
  return (
    <section
      aria-label="How a model is graded"
      className="rounded-xl border border-line bg-surface px-4 py-3.5"
    >
      <h2 className="text-2xs font-semibold tracking-[0.08em] text-ink-2 uppercase">
        How a model is graded
      </h2>
      <ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-relaxed text-ink-2 marker:text-ink-3">
        <li>
          The backend solves the model and compares the result with the known optimum (relative
          tolerance 10⁻⁶). Grading never calls the AI, so the AI does not grade its own work.
        </li>
        <li>
          The infeasible and unbounded problems pass only when the model is infeasible or unbounded
          too.
        </li>
        <li>
          When a prompt leaves a number out, the model must ask for exactly that number rather than
          invent it.
        </li>
        <li>
          The same suite runs from a terminal: <code className="font-mono">optimum-bench run</code>{' '}
          for the reference models, <code className="font-mono">optimum-bench llm</code> for the AI
          formulations.
        </li>
      </ul>
    </section>
  )
}
