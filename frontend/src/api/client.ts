import type {
  AppConfig,
  BenchmarkProblem,
  BenchmarkSummary,
  CheckRequest,
  CheckResponse,
  ExampleSummary,
  ExplainRequest,
  Explanation,
  FormulateEvent,
  ModelResult,
  SolveRequest,
} from './types'

/** Empty in development (Vite proxies /api); an absolute URL when deployed separately. */
const API_BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/+$/, '')

export type ApiErrorKind = 'network' | 'http' | 'timeout' | 'aborted'

export class ApiError extends Error {
  readonly kind: ApiErrorKind
  readonly status: number | null
  readonly detail: unknown
  /** Seconds the server asked to wait (Retry-After on a 429), when it said. */
  readonly retryAfter: number | null

  constructor(
    kind: ApiErrorKind,
    message: string,
    status: number | null = null,
    detail?: unknown,
    retryAfter: number | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.status = status
    this.detail = detail
    this.retryAfter = retryAfter
  }
}

export const isAbort = (err: unknown): boolean => err instanceof ApiError && err.kind === 'aborted'

interface RequestOptions {
  method?: 'GET' | 'POST'
  body?: unknown
  signal?: AbortSignal
  timeoutMs?: number
}

/** Combine the caller's AbortSignal with a timeout, remembering which one fired. */
function withTimeout(signal: AbortSignal | undefined, timeoutMs: number) {
  const controller = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  const onAbort = () => controller.abort()
  if (signal?.aborted) controller.abort()
  else signal?.addEventListener('abort', onAbort, { once: true })
  return {
    signal: controller.signal,
    timedOut: () => timedOut,
    dispose: () => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
    },
  }
}

const NETWORK_MESSAGE =
  "Can't reach the Optimum backend. Is it running on port 8000? (see README → Setup)"

function messageForStatus(status: number, detail: unknown): string {
  if (typeof detail === 'string' && detail) return detail
  if (status === 413) return 'That request is too large for the server.'
  if (status === 422) return 'The server rejected the request as invalid.'
  if (status === 429) return 'Too many requests. Please wait a moment and try again.'
  if (status >= 500) return 'The server hit an unexpected error. Check the backend logs.'
  return `Request failed (HTTP ${status}).`
}

/** Low-level fetch: JSON in, typed JSON out, every failure mapped to an ApiError. */
export async function requestRaw(path: string, opts: RequestOptions = {}): Promise<Response> {
  const { method = 'GET', body, signal, timeoutMs = 60_000 } = opts
  const t = withTimeout(signal, timeoutMs)
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: t.signal,
    })
    if (!res.ok) throw await errorFromResponse(res)
    return res
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (t.timedOut()) throw new ApiError('timeout', 'The server took too long to respond.')
    if (t.signal.aborted) throw new ApiError('aborted', 'Request cancelled.')
    throw new ApiError('network', NETWORK_MESSAGE)
  } finally {
    t.dispose()
  }
}

async function errorFromResponse(res: Response): Promise<ApiError> {
  let detail: unknown = null
  try {
    const data: unknown = await res.json()
    detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data
  } catch {
    // non-JSON error body
  }
  const wait = Number(res.headers.get('Retry-After'))
  const retryAfter = Number.isFinite(wait) && wait > 0 ? wait : null
  return new ApiError('http', messageForStatus(res.status, detail), res.status, detail, retryAfter)
}

export interface StreamOptions<E> {
  signal?: AbortSignal
  onEvent: (event: E) => void
  /** Give up when the server sends nothing for this long (it pings every 10 s while busy). */
  idleTimeoutMs?: number
}

/**
 * POST a JSON body and read the response as NDJSON (one JSON value per line), calling
 * `onEvent` for each as it arrives. Resolves when the stream ends.
 */
export async function streamNdjson<E>(
  path: string,
  body: unknown,
  { signal, onEvent, idleTimeoutMs = 45_000 }: StreamOptions<E>,
): Promise<void> {
  const controller = new AbortController()
  let timedOut = false
  let idle: ReturnType<typeof setTimeout> | undefined
  const armIdle = () => {
    clearTimeout(idle)
    idle = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, idleTimeoutMs)
  }
  const onAbort = () => controller.abort()
  if (signal?.aborted) controller.abort()
  else signal?.addEventListener('abort', onAbort, { once: true })
  armIdle()
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    })
    if (!res.ok) throw await errorFromResponse(res)
    if (!res.body) throw new ApiError('network', 'The server sent an empty response.')
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    const flush = (final: boolean) => {
      const lines = buffer.split('\n')
      buffer = final ? '' : (lines.pop() ?? '')
      for (const line of lines) {
        if (line.trim()) onEvent(JSON.parse(line) as E)
      }
    }
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      armIdle()
      buffer += decoder.decode(value, { stream: true })
      flush(false)
    }
    buffer += decoder.decode()
    flush(true)
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (timedOut) throw new ApiError('timeout', 'The server stopped responding.')
    if (controller.signal.aborted) throw new ApiError('aborted', 'Request cancelled.')
    if (err instanceof SyntaxError) {
      throw new ApiError('http', 'The server sent a response the app could not read.')
    }
    throw new ApiError('network', NETWORK_MESSAGE)
  } finally {
    clearTimeout(idle)
    signal?.removeEventListener('abort', onAbort)
  }
}

async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const res = await requestRaw(path, opts)
  return (await res.json()) as T
}

export const api = {
  config: (signal?: AbortSignal) => request<AppConfig>('/api/config', { signal }),
  examples: (signal?: AbortSignal) => request<ExampleSummary[]>('/api/examples', { signal }),
  example: (id: string, signal?: AbortSignal) =>
    request<BenchmarkProblem>(`/api/examples/${encodeURIComponent(id)}`, { signal }),
  solve: (req: SolveRequest, signal?: AbortSignal) =>
    request<ModelResult>('/api/solve', { method: 'POST', body: req, signal, timeoutMs: 90_000 }),
  /** English description -> model, streamed as progress / result / error events. */
  formulate: (
    prompt: string,
    onEvent: (event: FormulateEvent) => void,
    opts: { signal?: AbortSignal; useRecordings?: boolean } = {},
  ) =>
    streamNdjson<FormulateEvent>(
      '/api/formulate',
      { prompt, use_recordings: opts.useRecordings ?? true },
      { signal: opts.signal, onEvent },
    ),
  /** Plain-English explanation of the result; the server re-solves `ir` for the numbers. */
  explain: (req: ExplainRequest, signal?: AbortSignal) =>
    request<Explanation>('/api/explain', {
      method: 'POST',
      body: req,
      signal,
      timeoutMs: 120_000,
    }),
  /** The benchmark suite: each problem's known optimum, size and recorded AI answer. */
  benchmarks: (signal?: AbortSignal) => request<BenchmarkSummary[]>('/api/benchmarks', { signal }),
  /** Grade a model of a benchmark against its known optimum (the server solves; no AI call). */
  checkBenchmark: (id: string, req: CheckRequest, signal?: AbortSignal) =>
    request<CheckResponse>(`/api/benchmarks/${encodeURIComponent(id)}/check`, {
      method: 'POST',
      body: req,
      signal,
    }),
}
