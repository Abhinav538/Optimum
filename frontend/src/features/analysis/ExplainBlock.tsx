import { CircleAlert, Info, Sparkles } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { ApiError, api, isAbort } from '../../api/client'
import type { Explanation, ModelResult } from '../../api/types'
import { Button } from '../../components/Button'
import { SkeletonLines } from '../../components/Skeleton'
import { cn } from '../../lib/cn'
import { useStudio } from '../studio/store'

type State =
  | { status: 'loading'; result: ModelResult }
  | { status: 'done'; result: ModelResult; explanation: Explanation }
  | { status: 'error'; result: ModelResult; message: string; retry: boolean }

const CHECKED = "every number checked against the solver's results"

/**
 * "Explain this result": a few sentences about the result on screen. The server solves the
 * model again and checks every number the AI writes against what the solver reported.
 */
export function ExplainBlock() {
  const mode = useStudio((s) => s.config?.explanations ?? 'off')
  const result = useStudio((s) => s.result)
  const [state, setState] = useState<State | null>(null)
  const inFlight = useRef<AbortController | null>(null)

  // A new result (a slider moved, another model) makes an explanation of the old one stale.
  useEffect(() => () => inFlight.current?.abort(), [result])

  const explainable =
    result?.solution && (result.diagnosis !== null || result.solution.objective !== null)
  if (mode === 'off' || !result || !explainable) return null
  const current = state?.result === result ? state : null

  const explain = async () => {
    const { baseIr, overrides, solver } = useStudio.getState()
    if (!baseIr) return
    inFlight.current?.abort()
    const controller = new AbortController()
    inFlight.current = controller
    setState({ status: 'loading', result })
    try {
      const explanation = await api.explain({ ir: baseIr, overrides, solver }, controller.signal)
      setState({ status: 'done', result, explanation })
    } catch (err) {
      if (isAbort(err)) return
      // 503: nothing recorded for these numbers and no API key; retrying cannot help.
      const retry = !(err instanceof ApiError && (err.status === 503 || err.status === 422))
      const message = err instanceof Error ? err.message : 'Something went wrong.'
      setState({ status: 'error', result, message, retry })
    }
  }

  return (
    <div className="mt-4" data-testid="explain">
      {current === null && (
        <Button
          size="sm"
          variant="ghost"
          className="-ml-2"
          icon={<Sparkles className="size-3.5 text-accent" />}
          onClick={() => void explain()}
          title={
            mode === 'recorded'
              ? 'Replays a recorded explanation; a result changed by the sliders needs an API key'
              : 'A plain-English explanation of this result that cites only the solver’s numbers'
          }
        >
          Explain this result
        </Button>
      )}
      {current?.status === 'loading' && (
        <div aria-busy="true" aria-label="Explaining the result">
          <SkeletonLines lines={3} />
        </div>
      )}
      {current?.status === 'done' && <ExplanationView explanation={current.explanation} />}
      {current?.status === 'error' && (
        <div
          role={current.retry ? 'alert' : 'status'}
          className={cn(
            'flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-xs leading-relaxed',
            current.retry
              ? 'border-critical/40 bg-critical/[0.07] text-ink'
              : 'border-line bg-sunken text-ink-2',
          )}
        >
          {current.retry ? (
            <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-critical-text" aria-hidden />
          ) : (
            <Info className="mt-0.5 size-3.5 shrink-0 text-ink-3" aria-hidden />
          )}
          <p className="min-w-0 flex-1">{current.message}</p>
          {current.retry && (
            <Button size="sm" onClick={() => void explain()}>
              Try again
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

function ExplanationView({ explanation: e }: { explanation: Explanation }) {
  const caption =
    e.source === 'solver'
      ? (e.note ?? "The solver's own summary.")
      : e.source === 'recorded'
        ? `Recorded AI explanation · ${CHECKED}`
        : `AI explanation · ${CHECKED}`
  const details = [
    e.attempts > 1 ? `${e.attempts} attempts` : null,
    e.recorded_at ? `recorded ${e.recorded_at.slice(0, 10)}` : null,
  ].filter((part) => part !== null)
  const detail = e.source !== 'solver' && details.length ? details.join(', ') : undefined
  return (
    <figure
      className="rounded-lg border border-line bg-sunken px-3.5 py-3"
      data-testid="explanation"
    >
      <p className="text-xs leading-relaxed text-ink">{e.text}</p>
      <figcaption
        className="mt-2 flex items-start gap-1.5 text-2xs leading-relaxed text-ink-3"
        title={detail}
      >
        <Sparkles className="mt-0.5 size-3 shrink-0" aria-hidden />
        <span>{caption}</span>
      </figcaption>
    </figure>
  )
}
