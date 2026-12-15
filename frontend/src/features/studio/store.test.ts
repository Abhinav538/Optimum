import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../../api/client'
import type { FormulateEvent, ModelResult, SolveRequest } from '../../api/types'
import {
  MISSING_LABOR_RESULT,
  PRODUCT_MIX_EXAMPLE,
  PRODUCT_MIX_FORMULATE,
  PRODUCT_MIX_RESULT,
  clone,
} from '../../test/fixtures'
import { RESOLVE_INTERVAL_MS, __resetSolveScheduling, useStudio } from './store'

/** A solve mock whose responses the test releases explicitly (to model slow networks). */
function controllableSolve() {
  const calls: { req: SolveRequest; resolve(r: ModelResult): void; reject(e: unknown): void }[] = []
  const spy = vi.spyOn(api, 'solve').mockImplementation(
    (req) =>
      new Promise<ModelResult>((resolve, reject) => {
        calls.push({ req: clone(req), resolve, reject })
      }),
  )
  return { calls, spy }
}

function resultWithObjective(value: number): ModelResult {
  const r = clone(PRODUCT_MIX_RESULT)
  r.solution!.objective = value
  return r
}

const flush = () => new Promise((r) => setTimeout(r, 0))

/** A formulate mock that plays `events` and then ends the stream. */
function streamEvents(events: FormulateEvent[]) {
  return vi.spyOn(api, 'formulate').mockImplementation(async (_prompt, onEvent) => {
    for (const event of events) {
      await flush()
      onEvent(clone(event))
    }
  })
}

/** A formulate mock that never finishes on its own; it rejects when its signal aborts. */
function hangingFormulate() {
  return vi.spyOn(api, 'formulate').mockImplementation(
    (_prompt, _onEvent, opts = {}) =>
      new Promise<void>((_resolve, reject) => {
        opts.signal?.addEventListener('abort', () =>
          reject(new ApiError('aborted', 'Request cancelled.')),
        )
      }),
  )
}

const resultEvent = () =>
  PRODUCT_MIX_FORMULATE.find((e) => e.type === 'result') as Extract<
    FormulateEvent,
    { type: 'result' }
  >

beforeEach(() => {
  __resetSolveScheduling()
  useStudio.setState(useStudio.getInitialState(), true)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('studio store', () => {
  it('solves a newly loaded model without overrides', async () => {
    const { calls } = controllableSolve()
    useStudio.getState().setModel(PRODUCT_MIX_EXAMPLE.ir, {
      sourceText: PRODUCT_MIX_EXAMPLE.prompt,
      source: resultEvent().source,
    })
    expect(useStudio.getState().phase).toBe('solving')
    expect(calls).toHaveLength(1)
    expect(calls[0].req.overrides).toEqual({})
    expect(calls[0].req.plot_viewport).toBeNull()
    calls[0].resolve(clone(PRODUCT_MIX_RESULT))
    await flush()
    const state = useStudio.getState()
    expect(state.phase).toBe('ready')
    expect(state.resolving).toBe(false)
    expect(state.result?.solution?.objective).toBe(3600)
    // The plot window is pinned for the slider re-solves that follow.
    expect(state.viewport).toEqual(PRODUCT_MIX_RESULT.plot!.region!.viewport)
  })

  it('throttles slider changes into one request carrying the latest values', async () => {
    vi.useFakeTimers()
    const { calls } = controllableSolve()
    useStudio.getState().setModel(PRODUCT_MIX_EXAMPLE.ir, {
      sourceText: null,
      source: resultEvent().source,
    })
    calls[0].resolve(clone(PRODUCT_MIX_RESULT))
    await vi.runAllTimersAsync()

    const { setOverride } = useStudio.getState()
    setOverride('param:labor_hours', 170)
    setOverride('param:labor_hours', 180)
    setOverride('param:max_units', 90)
    expect(calls).toHaveLength(1) // nothing sent yet
    await vi.advanceTimersByTimeAsync(RESOLVE_INTERVAL_MS)
    expect(calls).toHaveLength(2)
    expect(calls[1].req.overrides).toEqual({ 'param:labor_hours': 180, 'param:max_units': 90 })
    expect(calls[1].req.plot_viewport).toEqual(PRODUCT_MIX_RESULT.plot!.region!.viewport)
  })

  it('never lets an older response overwrite a newer one', async () => {
    vi.useFakeTimers()
    const { calls } = controllableSolve()
    useStudio
      .getState()
      .setModel(PRODUCT_MIX_EXAMPLE.ir, { sourceText: null, source: resultEvent().source })
    calls[0].resolve(clone(PRODUCT_MIX_RESULT))
    await vi.runAllTimersAsync()

    useStudio.getState().setOverride('param:labor_hours', 170)
    await vi.advanceTimersByTimeAsync(RESOLVE_INTERVAL_MS)
    useStudio.getState().setOverride('param:labor_hours', 180)
    await vi.advanceTimersByTimeAsync(RESOLVE_INTERVAL_MS)
    expect(calls).toHaveLength(3)

    calls[2].resolve(resultWithObjective(3800)) // newer answer arrives first
    await vi.runAllTimersAsync()
    calls[1].resolve(resultWithObjective(3700)) // stale answer arrives late
    await vi.runAllTimersAsync()
    expect(useStudio.getState().result?.solution?.objective).toBe(3800)
    expect(useStudio.getState().resolving).toBe(false)
  })

  it('drops responses that belong to a previous model', async () => {
    const { calls } = controllableSolve()
    const { setModel } = useStudio.getState()
    setModel(PRODUCT_MIX_EXAMPLE.ir, { sourceText: null, source: resultEvent().source })
    setModel(
      { ...PRODUCT_MIX_EXAMPLE.ir, name: 'Second model' },
      { sourceText: null, source: resultEvent().source },
    )
    calls[1].resolve(resultWithObjective(1))
    calls[0].resolve(resultWithObjective(2))
    await flush()
    expect(useStudio.getState().result?.solution?.objective).toBe(1)
  })

  it('keeps the last good result and reports the error when a re-solve fails', async () => {
    vi.useFakeTimers()
    const { calls } = controllableSolve()
    useStudio
      .getState()
      .setModel(PRODUCT_MIX_EXAMPLE.ir, { sourceText: null, source: resultEvent().source })
    calls[0].resolve(clone(PRODUCT_MIX_RESULT))
    await vi.runAllTimersAsync()
    useStudio.getState().setOverride('param:labor_hours', 170)
    await vi.advanceTimersByTimeAsync(RESOLVE_INTERVAL_MS)
    calls[1].reject(new ApiError('network', "Can't reach the Optimum backend."))
    await vi.runAllTimersAsync()
    const state = useStudio.getState()
    expect(state.result?.solution?.objective).toBe(3600)
    expect(state.error?.title).toBe('Backend unreachable')
    expect(state.phase).toBe('ready')
  })

  it('resets the pinned view and re-solves when asked to fit', async () => {
    const { calls } = controllableSolve()
    useStudio
      .getState()
      .setModel(PRODUCT_MIX_EXAMPLE.ir, { sourceText: null, source: resultEvent().source })
    calls[0].resolve(clone(PRODUCT_MIX_RESULT))
    await flush()
    useStudio.getState().fitView()
    expect(calls).toHaveLength(2)
    expect(calls[1].req.plot_viewport).toBeNull()
  })

  it('streams a formulation, then solves the model it returns', async () => {
    const formulate = streamEvents(PRODUCT_MIX_FORMULATE)
    const { calls } = controllableSolve()
    useStudio.setState({ prompt: `  ${PRODUCT_MIX_EXAMPLE.prompt}  ` })
    const pending = useStudio.getState().submit()
    expect(useStudio.getState().phase).toBe('formulating')
    expect(useStudio.getState().steps.find((s) => s.state === 'active')?.id).toBe('read')
    await pending

    expect(formulate.mock.calls[0][0]).toBe(PRODUCT_MIX_EXAMPLE.prompt) // trimmed
    expect(calls).toHaveLength(1)
    expect(calls[0].req.ir).toEqual(resultEvent().ir)
    expect(calls[0].req.source_text).toBe(PRODUCT_MIX_EXAMPLE.prompt)
    let state = useStudio.getState()
    expect(state.source).toEqual(resultEvent().source)
    expect(state.notes).toEqual(resultEvent().notes)
    expect(state.steps.map((s) => s.state)).toEqual([
      'done',
      'done',
      'done',
      'done',
      'done',
      'active',
    ])

    calls[0].resolve(clone(PRODUCT_MIX_RESULT))
    await flush()
    state = useStudio.getState()
    expect(state.phase).toBe('ready')
    expect(state.steps.every((s) => s.state === 'done')).toBe(true)
  })

  it('shows a formulation error event and keeps the previous model', async () => {
    const { calls } = controllableSolve()
    useStudio
      .getState()
      .setModel(PRODUCT_MIX_EXAMPLE.ir, { sourceText: null, source: resultEvent().source })
    calls[0].resolve(clone(PRODUCT_MIX_RESULT))
    await flush()

    streamEvents([
      { type: 'status', step: 'read', label: 'Reading the problem' },
      { type: 'error', code: 'cannot_formulate', message: 'This asks for a poem.' },
    ])
    useStudio.setState({ prompt: 'Write me a poem' })
    await useStudio.getState().submit()
    const state = useStudio.getState()
    expect(state.error).toEqual({
      title: "That doesn't look like an optimization problem",
      message: 'This asks for a poem.',
    })
    expect(state.phase).toBe('ready')
    expect(state.result?.solution?.objective).toBe(3600)
    expect(state.steps.some((s) => s.state === 'error')).toBe(true)
    expect(calls).toHaveLength(1) // nothing new was solved
  })

  it('explains when live formulation is not available', async () => {
    vi.spyOn(api, 'formulate').mockRejectedValue(
      new ApiError('http', 'No Anthropic API key is configured.', 503),
    )
    useStudio.setState({ prompt: 'Minimize cost of something' })
    await useStudio.getState().submit()
    expect(useStudio.getState().error).toEqual({
      title: 'Live formulation is not available',
      message: 'No Anthropic API key is configured.',
    })
    expect(useStudio.getState().phase).toBe('idle')
  })

  it('reports a stream that ends without a result', async () => {
    streamEvents([{ type: 'status', step: 'read', label: 'Reading the problem' }])
    useStudio.setState({ prompt: 'Minimize cost' })
    await useStudio.getState().submit()
    expect(useStudio.getState().error?.title).toBe('Formulation failed')
  })

  it('cancels a formulation in flight without reporting an error', async () => {
    hangingFormulate()
    const solve = vi.spyOn(api, 'solve')
    useStudio.setState({ prompt: 'Minimize cost' })
    const pending = useStudio.getState().submit()
    useStudio.getState().cancelFormulation()
    await pending
    const state = useStudio.getState()
    expect(state.phase).toBe('idle')
    expect(state.error).toBeNull()
    expect(state.steps).toEqual([])
    expect(solve).not.toHaveBeenCalled()
  })

  it('lets a new prompt replace one still being formulated', async () => {
    const formulate = hangingFormulate()
    const { calls } = controllableSolve()
    useStudio.setState({ prompt: 'First prompt' })
    const first = useStudio.getState().submit()
    formulate.mockRestore()
    streamEvents(PRODUCT_MIX_FORMULATE)
    useStudio.setState({ prompt: PRODUCT_MIX_EXAMPLE.prompt })
    await useStudio.getState().submit()
    await first
    expect(calls).toHaveLength(1)
    expect(calls[0].req.source_text).toBe(PRODUCT_MIX_EXAMPLE.prompt)
    expect(useStudio.getState().error).toBeNull()
  })

  it("opens a benchmark's reference model without formulating", async () => {
    const formulate = vi.spyOn(api, 'formulate')
    vi.spyOn(api, 'example').mockResolvedValue(clone(PRODUCT_MIX_EXAMPLE))
    const { calls } = controllableSolve()
    await useStudio.getState().openBenchmark('product_mix')
    expect(formulate).not.toHaveBeenCalled()
    expect(calls).toHaveLength(1)
    const state = useStudio.getState()
    expect(state.prompt).toBe(PRODUCT_MIX_EXAMPLE.prompt)
    expect(state.source).toMatchObject({ kind: 'gold', example_id: 'product_mix' })
  })

  it('solves once the user enters a missing number, keeping the source', async () => {
    const { calls } = controllableSolve()
    const ir = MISSING_LABOR_RESULT.ir!
    const source = resultEvent().source
    useStudio.getState().setModel(ir, { sourceText: 'labor hours are limited', source })
    calls[0].resolve(clone(MISSING_LABOR_RESULT))
    await flush()
    expect(useStudio.getState().result?.validation.needs_input).toHaveLength(1)

    useStudio.getState().provideInputs({ labor_hours: 160 })
    expect(calls).toHaveLength(2)
    const labor = calls[1].req.ir.parameters?.find((p) => p.name === 'labor_hours')
    expect(labor?.value).toBe(160)
    expect(calls[1].req.ir.missing_info).toEqual(ir.missing_info) // kept: the value was entered
    expect(useStudio.getState().source).toEqual(source)
    expect(ir.parameters?.find((p) => p.name === 'labor_hours')?.value).toBeNull() // not mutated
  })
})
