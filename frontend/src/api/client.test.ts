import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api, streamNdjson } from './client'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('api client', () => {
  it('maps network failures to a friendly ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    const err = await api.config().catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ kind: 'network' })
    expect((err as ApiError).message).toMatch(/Can't reach the Optimum backend/)
  })

  it('surfaces the server detail for HTTP errors', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          new Response(JSON.stringify({ detail: 'Unknown example' }), { status: 404 }),
        ),
    )
    await expect(api.example('nope')).rejects.toMatchObject({
      kind: 'http',
      status: 404,
      message: 'Unknown example',
    })
  })

  it('posts JSON and returns the parsed body', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true })))
    vi.stubGlobal('fetch', fetchMock)
    await api.solve({
      ir: {
        name: 'm',
        variables: [],
        objective: { sense: 'maximize', name: 'z', expression: '0' },
      },
    })
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/solve')
    expect(init.method).toBe('POST')
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' })
    expect(JSON.parse(String(init.body)).ir.name).toBe('m')
  })

  it('distinguishes cancellation from failure', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener('abort', () =>
              reject(new DOMException('aborted', 'AbortError')),
            )
          }),
      ),
    )
    const controller = new AbortController()
    const pending = api.config(controller.signal)
    controller.abort()
    await expect(pending).rejects.toMatchObject({ kind: 'aborted' })
  })
})

/** A streamed response body that sends `chunks` (strings) and then either closes or hangs. */
function ndjsonResponse(chunks: string[], { hang = false } = {}): Response {
  const encoder = new TextEncoder()
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      if (!hang) controller.close()
    },
  })
  return new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } })
}

/** fetch that resolves with `response` but honours the abort signal, like the real one. */
function abortableFetch(response: Response) {
  return vi.fn((_url: string, init: RequestInit) => {
    const reader = response.body!.getReader()
    const body = new ReadableStream<Uint8Array>({
      async pull(controller) {
        const aborted = new Promise<never>((_resolve, reject) => {
          if (init.signal?.aborted) reject(new DOMException('aborted', 'AbortError'))
          init.signal?.addEventListener('abort', () =>
            reject(new DOMException('aborted', 'AbortError')),
          )
        })
        const { value, done } = await Promise.race([reader.read(), aborted])
        if (done) controller.close()
        else controller.enqueue(value)
      },
    })
    return Promise.resolve(new Response(body, { status: response.status }))
  })
}

describe('streamNdjson', () => {
  it('parses events split across chunks, including a last line without a newline', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          ndjsonResponse([
            '{"type":"status","st',
            'ep":"read","label":"Reading"}\n{"type":"ping"}\n\n',
            '{"type":"error","code":"x","message":"é"}',
          ]),
        ),
    )
    const events: unknown[] = []
    await streamNdjson('/api/formulate', { prompt: 'p' }, { onEvent: (e) => events.push(e) })
    expect(events).toEqual([
      { type: 'status', step: 'read', label: 'Reading' },
      { type: 'ping' },
      { type: 'error', code: 'x', message: 'é' },
    ])
  })

  it('maps an HTTP error before the stream starts', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Slow down' }), {
          status: 429,
          headers: { 'Retry-After': '20' },
        }),
      ),
    )
    await expect(streamNdjson('/api/formulate', {}, { onEvent: () => {} })).rejects.toMatchObject({
      kind: 'http',
      status: 429,
      message: 'Slow down',
    })
  })

  it('reports a malformed line as an unreadable response', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(ndjsonResponse(['{"type":\n'])))
    await expect(streamNdjson('/api/formulate', {}, { onEvent: () => {} })).rejects.toMatchObject({
      kind: 'http',
      message: expect.stringMatching(/could not read/),
    })
  })

  it('gives up when the server goes quiet', async () => {
    vi.stubGlobal('fetch', abortableFetch(ndjsonResponse(['{"type":"ping"}\n'], { hang: true })))
    const events: unknown[] = []
    await expect(
      streamNdjson('/api/formulate', {}, { onEvent: (e) => events.push(e), idleTimeoutMs: 30 }),
    ).rejects.toMatchObject({ kind: 'timeout' })
    expect(events).toEqual([{ type: 'ping' }])
  })

  it('stops when the caller aborts', async () => {
    vi.stubGlobal('fetch', abortableFetch(ndjsonResponse([], { hang: true })))
    const controller = new AbortController()
    const pending = streamNdjson(
      '/api/formulate',
      {},
      { onEvent: () => {}, signal: controller.signal },
    )
    controller.abort()
    await expect(pending).rejects.toMatchObject({ kind: 'aborted' })
  })

  it('formulate posts the prompt and the recordings flag', async () => {
    const fetchMock = vi.fn().mockResolvedValue(ndjsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)
    await api.formulate('Maximize profit', () => {}, { useRecordings: false })
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/formulate')
    expect(JSON.parse(String(init.body))).toEqual({
      prompt: 'Maximize profit',
      use_recordings: false,
    })
  })
})
