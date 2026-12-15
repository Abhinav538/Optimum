import { create } from 'zustand'

import { ApiError, api, isAbort } from '../../api/client'
import type {
  AppConfig,
  ExampleSummary,
  FormulateErrorEvent,
  FormulateResultEvent,
  FormulationSource,
  Issue,
  ModelIR,
  ModelResult,
  SolverChoice,
  Viewport,
} from '../../api/types'
import { applyInputs } from './inputs'

export type StepState = 'pending' | 'active' | 'done' | 'error'

export interface ProgressStep {
  id: string
  label: string
  state: StepState
}

export interface StudioError {
  title: string
  message: string
}

export interface HoverState {
  constraintId: string | null
  tunableId: string | null
}

export type Phase = 'idle' | 'formulating' | 'solving' | 'ready'

export interface ModelOptions {
  sourceText: string | null
  /** Where the model came from (shown as a badge next to the formulation). */
  source: FormulationSource
  /** What the server changed or noticed while formulating (shown under Checks). */
  notes?: string[]
  /** Validation errors in the AI's first draft that its second attempt fixed. */
  repairedIssues?: Issue[]
}

export interface StudioState {
  config: AppConfig | null
  examples: ExampleSummary[]
  bootError: StudioError | null

  prompt: string
  /** The model as formulated or loaded, with any entered numbers. Sliders apply server-side. */
  baseIr: ModelIR | null
  /** The prompt that produced `baseIr`, used to highlight each constraint's source phrase. */
  sourceText: string | null
  source: FormulationSource | null
  notes: string[]
  repairedIssues: Issue[]
  overrides: Record<string, number>
  solver: SolverChoice
  plotAxes: [string, string] | null
  /** Plot window pinned while sliders move, so the picture does not jump. */
  viewport: Viewport | null

  result: ModelResult | null
  phase: Phase
  /** A re-solve (slider, solver switch) is in flight; the previous result stays visible. */
  resolving: boolean
  steps: ProgressStep[]
  error: StudioError | null
  hover: HoverState

  init(): Promise<void>
  setPrompt(text: string): void
  /** Formulate the prompt (live, or from its recording), then solve. */
  submit(): Promise<void>
  cancelFormulation(): void
  /** Put an example's prompt in the box and formulate it. */
  loadExample(id: string): Promise<void>
  /** Open a benchmark's reference model directly (no formulation step). */
  openBenchmark(id: string): Promise<void>
  setModel(ir: ModelIR, opts: ModelOptions): void
  /** Fill in numbers the description did not give, then solve. Keys come from `inputKey`. */
  provideInputs(values: Record<string, number>): void
  setOverride(id: string, value: number): void
  resetOverride(id: string): void
  resetOverrides(): void
  setSolver(solver: SolverChoice): void
  setPlotAxes(axes: [string, string] | null): void
  fitView(): void
  hoverConstraint(id: string | null): void
  hoverTunable(id: string | null): void
  dismissError(): void
}

/** Slider re-solves fire at most this often while dragging (trailing throttle). */
export const RESOLVE_INTERVAL_MS = 150

const FORMULATE_STEPS: [string, string][] = [
  ['read', 'Reading the problem'],
  ['data', 'Collecting the data'],
  ['variables', 'Defining variables'],
  ['constraints', 'Building constraints'],
  ['validate', 'Validating'],
  ['solve', 'Solving'],
]

export function freshSteps(): ProgressStep[] {
  return FORMULATE_STEPS.map(([id, label]) => ({ id, label, state: 'pending' }))
}

/** Mark every step before `id` done, `id` active (or `final`), and the rest pending. */
export function advanceSteps(steps: ProgressStep[], id: string, final?: StepState): ProgressStep[] {
  const at = steps.findIndex((s) => s.id === id)
  return steps.map((s, i) => ({
    ...s,
    state: i < at ? 'done' : i === at ? (final ?? 'active') : 'pending',
  }))
}

const failSteps = (steps: ProgressStep[]): ProgressStep[] =>
  steps.map((s) => (s.state === 'active' ? { ...s, state: 'error' } : s))

export function toStudioError(err: unknown, title = 'Something went wrong'): StudioError {
  if (err instanceof ApiError) {
    if (err.kind === 'network') return { title: 'Backend unreachable', message: err.message }
    if (err.kind === 'timeout') return { title: 'Request timed out', message: err.message }
    if (err.status === 429) return { title: 'Slow down a little', message: err.message }
    if (err.status === 503)
      return { title: 'Live formulation is not available', message: err.message }
    return { title, message: err.message }
  }
  return { title, message: err instanceof Error ? err.message : String(err) }
}

const FORMULATION_ERROR_TITLES: Record<string, string> = {
  cannot_formulate: "That doesn't look like an optimization problem",
  refusal: 'The request was declined',
  auth: 'The API key was rejected',
  overloaded: 'The AI service is busy',
  upstream_rate_limited: 'The AI service is busy',
  timeout: 'Formulation took too long',
  truncated: 'The model is too large',
}

export function formulationError(event: FormulateErrorEvent): StudioError {
  return {
    title: FORMULATION_ERROR_TITLES[event.code] ?? 'Formulation failed',
    message: event.message,
  }
}

const GOLD_SOURCE = (exampleId: string): FormulationSource => ({
  kind: 'gold',
  model: null,
  attempts: 0,
  elapsed_ms: null,
  recorded_at: null,
  usage: {},
  example_id: exampleId,
})

// ---------------------------------------------------------------------------------------------
// Request scheduling lives outside the store state: timers and controllers are not UI state.

let issued = 0 // sequence number of the last solve request sent
let shown = 0 // sequence number of the result on screen
let floor = 0 // responses below this belong to a previous model / solver / axes and are dropped
let throttle: ReturnType<typeof setTimeout> | null = null
const inFlight = new Map<number, AbortController>()
let formulation: AbortController | null = null
let booting: Promise<void> | null = null

function cancelPending() {
  if (throttle) clearTimeout(throttle)
  throttle = null
  for (const c of inFlight.values()) c.abort()
  inFlight.clear()
  floor = issued + 1
}

type SetState = (partial: Partial<StudioState>) => void
type GetState = () => StudioState

async function solveNow(get: GetState, set: SetState, initial: boolean): Promise<void> {
  const { baseIr, overrides, solver, plotAxes, viewport, sourceText } = get()
  if (!baseIr) return
  const seq = ++issued
  const controller = new AbortController()
  inFlight.set(seq, controller)
  set(initial ? { phase: 'solving', resolving: true } : { resolving: true })
  try {
    const result = await api.solve(
      {
        ir: baseIr,
        overrides,
        solver,
        plot_axes: plotAxes,
        plot_viewport: viewport,
        source_text: sourceText,
      },
      controller.signal,
    )
    if (seq < floor || seq < shown) return // superseded by a newer model or a newer answer
    shown = seq
    const region = result.plot?.region
    set({
      result,
      phase: 'ready',
      error: null,
      viewport: region ? region.viewport : null,
      steps: get().steps.map((s) => ({ ...s, state: s.state === 'error' ? s.state : 'done' })),
    })
  } catch (err) {
    if (isAbort(err) || seq < floor) return
    set({
      phase: get().result ? 'ready' : 'idle',
      error: toStudioError(err, 'Solve failed'),
      steps: failSteps(get().steps),
    })
  } finally {
    inFlight.delete(seq)
    if (inFlight.size === 0) set({ resolving: false })
  }
}

/** Trailing throttle: the solve fires `delay` ms after the first change and reads the latest state. */
function scheduleSolve(get: GetState, set: SetState, delay = RESOLVE_INTERVAL_MS) {
  if (throttle) return
  set({ resolving: true })
  throttle = setTimeout(() => {
    throttle = null
    void solveNow(get, set, false)
  }, delay)
}

/** Re-solve the same model from scratch (new solver / axes / view): drop anything in flight. */
function restartSolve(get: GetState, set: SetState) {
  cancelPending()
  void solveNow(get, set, false)
}

export const useStudio = create<StudioState>()((set, get) => ({
  config: null,
  examples: [],
  bootError: null,

  prompt: '',
  baseIr: null,
  sourceText: null,
  source: null,
  notes: [],
  repairedIssues: [],
  overrides: {},
  solver: 'auto',
  plotAxes: null,
  viewport: null,

  result: null,
  phase: 'idle',
  resolving: false,
  steps: [],
  error: null,
  hover: { constraintId: null, tunableId: null },

  async init() {
    // StrictMode mounts twice in development: share one boot instead of racing two.
    if (booting) return booting
    if (get().config && !get().bootError) return
    booting = (async () => {
      try {
        const [config, examples] = await Promise.all([api.config(), api.examples()])
        set({ config, examples, bootError: null })
        if (!get().baseIr && examples.length > 0) await get().loadExample(examples[0].id)
      } catch (err) {
        set({ bootError: toStudioError(err, 'Could not load the studio') })
      }
    })()
    try {
      await booting
    } finally {
      booting = null
    }
  },

  setPrompt(text) {
    set({ prompt: text })
  },

  async submit() {
    const prompt = get().prompt.trim()
    if (!prompt) return
    formulation?.abort()
    cancelPending()
    const controller = new AbortController()
    formulation = controller
    set({ phase: 'formulating', error: null, steps: advanceSteps(freshSteps(), 'read') })

    let result = null as FormulateResultEvent | null
    let failure = null as FormulateErrorEvent | null
    try {
      await api.formulate(
        prompt,
        (event) => {
          if (controller.signal.aborted) return
          if (event.type === 'status') {
            const relabeled = get().steps.map((s) =>
              s.id === event.step ? { ...s, label: event.label } : s,
            )
            set({ steps: advanceSteps(relabeled, event.step) })
          } else if (event.type === 'result') {
            result = event
          } else if (event.type === 'error') {
            failure = event
          }
        },
        { signal: controller.signal },
      )
    } catch (err) {
      if (isAbort(err) || controller.signal.aborted) return
      set({
        phase: get().result ? 'ready' : 'idle',
        error: toStudioError(err, 'Formulation failed'),
        steps: failSteps(get().steps),
      })
      return
    } finally {
      if (formulation === controller) formulation = null
    }
    if (controller.signal.aborted) return

    if (failure || !result) {
      set({
        phase: get().result ? 'ready' : 'idle',
        error: failure
          ? formulationError(failure)
          : {
              title: 'Formulation failed',
              message: 'The server closed the connection before the model was ready. Try again.',
            },
        steps: failSteps(get().steps),
      })
      return
    }
    get().setModel(result.ir, {
      sourceText: prompt,
      source: result.source,
      notes: result.notes,
      repairedIssues: result.repaired_issues,
    })
  },

  cancelFormulation() {
    if (!formulation) return
    formulation.abort()
    formulation = null
    set({ phase: get().result ? 'ready' : 'idle', steps: [] })
  },

  async loadExample(id) {
    const example = get().examples.find((e) => e.id === id)
    if (!example) return
    set({ prompt: example.prompt })
    await get().submit()
  },

  async openBenchmark(id) {
    formulation?.abort()
    cancelPending()
    const controller = new AbortController()
    formulation = controller
    set({ phase: 'formulating', error: null, steps: [] })
    try {
      const problem = await api.example(id, controller.signal)
      if (controller.signal.aborted) return
      set({ prompt: problem.prompt })
      get().setModel(problem.ir, { sourceText: problem.prompt, source: GOLD_SOURCE(id) })
    } catch (err) {
      if (isAbort(err) || controller.signal.aborted) return
      set({
        phase: get().result ? 'ready' : 'idle',
        error: toStudioError(err, 'Could not open the benchmark'),
      })
    } finally {
      if (formulation === controller) formulation = null
    }
  },

  setModel(ir, { sourceText, source, notes = [], repairedIssues = [] }) {
    cancelPending()
    set({
      baseIr: ir,
      sourceText,
      source,
      notes,
      repairedIssues,
      overrides: {},
      plotAxes: null,
      viewport: null,
      error: null,
      hover: { constraintId: null, tunableId: null },
      steps: get().steps.length ? advanceSteps(get().steps, 'solve') : [],
    })
    void solveNow(get, set, true)
  },

  provideInputs(values) {
    const { baseIr, result, sourceText, source, notes, repairedIssues } = get()
    const needed = result?.validation.needs_input ?? []
    if (!baseIr || !source || needed.length === 0) return
    get().setModel(applyInputs(baseIr, needed, values), {
      sourceText,
      source,
      notes,
      repairedIssues,
    })
  },

  setOverride(id, value) {
    if (!Number.isFinite(value)) return
    set({ overrides: { ...get().overrides, [id]: value } })
    scheduleSolve(get, set)
  },

  resetOverride(id) {
    const rest = { ...get().overrides }
    delete rest[id]
    set({ overrides: rest })
    scheduleSolve(get, set, 0)
  },

  resetOverrides() {
    if (Object.keys(get().overrides).length === 0) return
    set({ overrides: {} })
    restartSolve(get, set)
  },

  setSolver(solver) {
    if (solver === get().solver) return
    set({ solver })
    if (get().baseIr) restartSolve(get, set)
  },

  setPlotAxes(axes) {
    set({ plotAxes: axes, viewport: null })
    if (get().baseIr) restartSolve(get, set)
  },

  fitView() {
    set({ viewport: null })
    if (get().baseIr) restartSolve(get, set)
  },

  hoverConstraint(id) {
    if (get().hover.constraintId !== id) set({ hover: { ...get().hover, constraintId: id } })
  },

  hoverTunable(id) {
    if (get().hover.tunableId !== id) set({ hover: { ...get().hover, tunableId: id } })
  },

  dismissError() {
    set({ error: null })
  },
}))

/** Test helper: reset module-level scheduling state between tests. */
export function __resetSolveScheduling() {
  cancelPending()
  formulation?.abort()
  formulation = null
  issued = 0
  shown = 0
  floor = 0
}
