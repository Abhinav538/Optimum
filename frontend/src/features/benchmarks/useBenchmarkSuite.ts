import { useCallback, useEffect, useRef, useState } from 'react'

import { ApiError, api, isAbort } from '../../api/client'
import type { BenchmarkSummary, CheckResponse, FormulateResultEvent } from '../../api/types'

/** Where the AI column's models come from. */
export type AiSource = 'recorded' | 'live'

export interface AiRun {
  source: AiSource
  attempts: number
  elapsedMs: number | null
  outputTokens: number | null
  recordedAt: string | null
}

export type RunState =
  | { phase: 'idle' }
  | { phase: 'running'; label: string }
  | { phase: 'done'; check: CheckResponse; ai?: AiRun }
  | { phase: 'error'; message: string }

export interface LiveProgress {
  running: boolean
  done: number
  total: number
}

export interface BenchmarkSuite {
  benchmarks: BenchmarkSummary[] | null
  loadError: string | null
  /** The reference model of each benchmark, solved and graded when the page opens. */
  reference: Record<string, RunState>
  /** The AI's model of each benchmark: replayed recordings, or a live run. */
  ai: Record<string, RunState>
  aiSource: AiSource | null
  live: LiveProgress
  /** Load the list again after a failed load. */
  reload(): void
  runLive(): void
  cancelLive(): void
}

const CHECK_CONCURRENCY = 4
const MAX_RATE_LIMIT_RETRIES = 3

/**
 * The benchmark suite and its runs. Opening the page grades every reference model and every
 * recorded AI answer (both only solve, so they are cheap). A live run formulates each prompt
 * through /api/formulate, one at a time, then grades the model it got.
 */
export function useBenchmarkSuite(): BenchmarkSuite {
  const [benchmarks, setBenchmarks] = useState<BenchmarkSummary[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reference, setReference] = useState<Record<string, RunState>>({})
  const [ai, setAi] = useState<Record<string, RunState>>({})
  const [aiSource, setAiSource] = useState<AiSource | null>(null)
  const [live, setLive] = useState<LiveProgress>({ running: false, done: 0, total: 0 })
  const [attempt, setAttempt] = useState(0)
  const liveRun = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const setRef = (id: string, state: RunState) => setReference((r) => ({ ...r, [id]: state }))
    const setAiRow = (id: string, state: RunState) => setAi((a) => ({ ...a, [id]: state }))

    api
      .benchmarks(signal)
      .then((list) => {
        setBenchmarks(list)
        setReference(Object.fromEntries(list.map((b) => [b.id, running('Queued')])))
        void pool(list, CHECK_CONCURRENCY, async (b) => {
          setRef(b.id, running('Solving…'))
          setRef(b.id, await grade(b.id, { source: 'reference' }, signal))
        })
        const recorded = list.filter((b) => b.recording)
        if (recorded.length === 0) return
        setAiSource('recorded')
        setAi(Object.fromEntries(recorded.map((b) => [b.id, running('Queued')])))
        void pool(recorded, CHECK_CONCURRENCY, async (b) => {
          setAiRow(b.id, running('Grading the recorded answer…'))
          const state = await grade(b.id, { source: 'recorded' }, signal)
          setAiRow(b.id, withRecording(state))
        })
      })
      .catch((err: unknown) => {
        if (isAbort(err)) return
        setLoadError(err instanceof Error ? err.message : 'Could not load the benchmarks.')
      })
    return () => {
      controller.abort()
      liveRun.current?.abort()
    }
  }, [attempt])

  const reload = useCallback(() => {
    setLoadError(null)
    setAttempt((a) => a + 1)
  }, [])

  const runLive = useCallback(() => {
    if (!benchmarks || liveRun.current) return
    const controller = new AbortController()
    liveRun.current = controller
    const setRow = (id: string, state: RunState) => setAi((a) => ({ ...a, [id]: state }))
    setAiSource('live')
    setAi(Object.fromEntries(benchmarks.map((b) => [b.id, running('Queued')])))
    setLive({ running: true, done: 0, total: benchmarks.length })
    void (async () => {
      for (const b of benchmarks) {
        if (controller.signal.aborted) break
        await formulateAndGrade(b, controller.signal, (state) => setRow(b.id, state))
        setLive((l) => ({ ...l, done: l.done + 1 }))
      }
      if (controller.signal.aborted) {
        // Rows that never ran go back to blank rather than claiming to be queued.
        setAi((a) =>
          Object.fromEntries(
            Object.entries(a).map(([id, s]) => [id, s.phase === 'running' ? IDLE : s]),
          ),
        )
      }
      if (liveRun.current === controller) liveRun.current = null
      setLive((l) => ({ ...l, running: false }))
    })()
  }, [benchmarks])

  const cancelLive = useCallback(() => {
    liveRun.current?.abort()
  }, [])

  return {
    benchmarks,
    loadError,
    reference,
    ai,
    aiSource,
    live,
    reload,
    runLive,
    cancelLive,
  }
}

const IDLE: RunState = { phase: 'idle' }

function running(label: string): RunState {
  return { phase: 'running', label }
}

async function grade(
  id: string,
  req: Parameters<typeof api.checkBenchmark>[1],
  signal: AbortSignal,
): Promise<RunState> {
  try {
    return { phase: 'done', check: await api.checkBenchmark(id, req, signal) }
  } catch (err) {
    if (isAbort(err)) return IDLE
    return { phase: 'error', message: err instanceof Error ? err.message : 'The check failed.' }
  }
}

function withRecording(state: RunState): RunState {
  if (state.phase !== 'done' || !state.check.recording) return state
  const r = state.check.recording
  return {
    ...state,
    ai: {
      source: 'recorded',
      attempts: r.attempts,
      elapsedMs: r.elapsed_ms,
      outputTokens: r.output_tokens,
      recordedAt: r.recorded_at,
    },
  }
}

/** Formulate one prompt live (waiting out rate limits), then grade the model. */
async function formulateAndGrade(
  b: BenchmarkSummary,
  signal: AbortSignal,
  update: (state: RunState) => void,
): Promise<void> {
  for (let retry = 0; ; retry++) {
    update(running('Formulating…'))
    const got: { result?: FormulateResultEvent; error?: string } = {}
    try {
      await api.formulate(
        b.prompt,
        (event) => {
          if (event.type === 'result') got.result = event
          else if (event.type === 'error') got.error = event.message
          else if (event.type === 'status') update(running(event.label))
        },
        { signal, useRecordings: false },
      )
    } catch (err) {
      if (isAbort(err)) return update(IDLE)
      if (err instanceof ApiError && err.status === 429 && retry < MAX_RATE_LIMIT_RETRIES) {
        const wait = Math.ceil(err.retryAfter ?? 30)
        update(running(`Rate limited: retrying in ${wait} s…`))
        if (!(await sleep(wait * 1000, signal))) return update(IDLE)
        continue
      }
      return update({ phase: 'error', message: err instanceof Error ? err.message : 'Failed.' })
    }
    const result = got.result
    if (!result) {
      return update({ phase: 'error', message: got.error ?? 'The AI returned no model.' })
    }
    if (result.source.kind !== 'live') {
      // Without an API key the server serves the reference model: that is not the AI's work.
      return update({
        phase: 'error',
        message: 'The backend did not formulate it live (no API key?).',
      })
    }
    update(running('Grading…'))
    const state = await grade(b.id, { source: 'model', ir: result.ir }, signal)
    if (state.phase !== 'done') return update(state)
    return update({
      ...state,
      ai: {
        source: 'live',
        attempts: result.source.attempts,
        elapsedMs: result.source.elapsed_ms,
        outputTokens: result.source.usage.output_tokens ?? null,
        recordedAt: null,
      },
    })
  }
}

/** Resolves true after `ms`, or false as soon as `signal` aborts. */
function sleep(ms: number, signal: AbortSignal): Promise<boolean> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve(false)
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve(true)
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      resolve(false)
    }
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

/** Run `work` over `items`, at most `size` at a time. */
async function pool<T>(items: T[], size: number, work: (item: T) => Promise<void>): Promise<void> {
  const queue = [...items]
  const worker = async () => {
    for (let item = queue.shift(); item !== undefined; item = queue.shift()) await work(item)
  }
  await Promise.all(Array.from({ length: Math.min(size, queue.length) }, worker))
}
