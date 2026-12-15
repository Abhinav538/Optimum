import {
  ArrowRight,
  Check,
  CircleX,
  CornerDownLeft,
  Info,
  LoaderCircle,
  Sparkles,
} from 'lucide-react'
import { useLayoutEffect, useMemo, useRef, type KeyboardEvent } from 'react'

import type { ExampleSummary, SolverChoice } from '../../api/types'
import { Button } from '../../components/Button'
import { Kbd } from '../../components/Kbd'
import { Select } from '../../components/Select'
import { cn } from '../../lib/cn'
import { MOD_KEY } from '../../lib/platform'
import { findPhrase, normalizePrompt, segmentText, type Span } from '../../lib/text'
import { useStudio, type ProgressStep } from './store'

const SOLVER_LABELS: Record<string, string> = {
  highs: 'HiGHS',
  glop: 'GLOP (OR-Tools)',
  cpsat: 'CP-SAT (OR-Tools)',
}

/** Why a solver is greyed out for the model on screen. */
const FITS: Record<string, string> = {
  glop: 'LP only',
  cpsat: 'integer only',
}

/** Source phrases to highlight for whatever constraint or slider is hovered. */
function useHighlights(prompt: string): (Span & { tone: string })[] {
  const hover = useStudio((s) => s.hover)
  const ir = useStudio((s) => s.baseIr)
  const tunables = useStudio((s) => s.result?.tunables)
  return useMemo(() => {
    if (!ir || (!hover.constraintId && !hover.tunableId)) return []
    const phrases = new Set<string>()
    const constraintPhrase = (id: string | null) => {
      const c = id ? ir.constraints?.find((k) => k.id === id) : undefined
      if (c?.source_text) phrases.add(c.source_text)
    }
    constraintPhrase(hover.constraintId)
    const tunable = hover.tunableId ? tunables?.find((t) => t.id === hover.tunableId) : undefined
    if (tunable) {
      const target = tunable.target
      if (target.type === 'param') {
        const param = ir.parameters?.find((p) => p.name === target.param)
        if (param?.source_text) phrases.add(param.source_text)
      }
      tunable.constraint_ids.forEach(constraintPhrase)
    }
    const spans: (Span & { tone: string })[] = []
    for (const phrase of phrases) {
      const span = findPhrase(prompt, phrase)
      if (span) spans.push({ ...span, tone: 'hot' })
    }
    return spans
  }, [ir, hover, tunables, prompt])
}

/** One example of each thing the Studio does; the Benchmarks page lists the rest. */
const FEATURED = new Set([
  'product_mix',
  'missing_labor',
  'transportation',
  'facility_location',
  'infeasible_production',
  'unbounded_promotion',
])

function featuredExamples(examples: ExampleSummary[], activePrompt: string | null) {
  const chips = examples.filter((ex) => FEATURED.has(ex.id))
  // An example opened from the Benchmarks page keeps a (lit) chip while it is on screen.
  const active = examples.find((ex) => activePrompt === normalizePrompt(ex.prompt))
  if (active && !chips.includes(active)) chips.push(active)
  return chips.length > 0 ? chips : examples
}

export function PromptPanel() {
  const prompt = useStudio((s) => s.prompt)
  const setPrompt = useStudio((s) => s.setPrompt)
  const submit = useStudio((s) => s.submit)
  const examples = useStudio((s) => s.examples)
  const loadExample = useStudio((s) => s.loadExample)
  const sourceText = useStudio((s) => s.sourceText)
  const cancelFormulation = useStudio((s) => s.cancelFormulation)
  const phase = useStudio((s) => s.phase)
  const steps = useStudio((s) => s.steps)
  const solver = useStudio((s) => s.solver)
  const setSolver = useStudio((s) => s.setSolver)
  const problemClass = useStudio((s) => s.result?.validation.stats?.problem_class ?? null)
  const config = useStudio((s) => s.config)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const busy = phase === 'formulating' || phase === 'solving'
  const maxChars = config?.limits.max_prompt_chars ?? 4000
  // The chip for the example behind the model on screen stays lit.
  const activePrompt = sourceText ? normalizePrompt(sourceText) : null
  const isExample = examples.some((ex) => normalizePrompt(ex.prompt) === normalizePrompt(prompt))
  const chips = featuredExamples(examples, activePrompt)
  const customBlocked = config !== null && !config.llm_available && !isExample && !!prompt.trim()
  const highlights = useHighlights(prompt)
  const segments = useMemo(() => segmentText(prompt, highlights), [prompt, highlights])

  // Grow with the text (the mirror behind it must wrap identically, so no inner scrollbar).
  useLayoutEffect(() => {
    const ta = textareaRef.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = `${Math.max(ta.scrollHeight, 92)}px`
  }, [prompt])

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault()
      if (!busy) void submit()
    } else if (e.key === 'Escape' && phase === 'formulating') {
      e.preventDefault()
      cancelFormulation()
    }
  }

  const solverOptions = [
    { value: 'auto', label: 'Auto' },
    ...(config?.solvers ?? []).map((s) => {
      const fits = problemClass === null || s.handles.includes(problemClass)
      const label = SOLVER_LABELS[s.id] ?? s.name
      return {
        value: s.id,
        label: fits ? label : `${label}: ${FITS[s.id] ?? 'not for this model'}`,
        // The current choice stays selectable, so the select never shows a disabled value.
        disabled: !s.available || (!fits && s.id !== solver),
      }
    }),
  ]

  return (
    <section
      aria-label="Problem description"
      className="rounded-xl border border-line bg-surface p-4"
    >
      <div className="mb-2.5 flex items-center justify-between gap-3">
        <label
          htmlFor="prompt"
          className="text-2xs font-semibold tracking-[0.08em] text-ink-2 uppercase"
        >
          Describe your optimization problem
        </label>
        <div className="flex items-center gap-2">
          <span className="text-2xs text-ink-3">Solver</span>
          <Select
            aria-label="Solver"
            value={solver}
            onChange={(e) => setSolver(e.target.value as SolverChoice)}
            options={solverOptions}
            className="w-40"
          />
        </div>
      </div>

      {/* Mirror and textarea must share every font metric, so the size is set on the wrapper. */}
      <div className="relative rounded-lg border border-line-strong bg-sunken text-[15px] transition-colors focus-within:border-accent/60">
        <div
          aria-hidden
          className="prompt-mirror pointer-events-none absolute inset-0 overflow-hidden text-transparent"
        >
          {segments.map((seg, i) =>
            seg.tone ? (
              <mark key={i} data-tone={seg.tone}>
                {seg.text}
              </mark>
            ) : (
              <span key={i}>{seg.text}</span>
            ),
          )}
          {'​'}
        </div>
        <textarea
          id="prompt"
          ref={textareaRef}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={onKeyDown}
          maxLength={maxChars}
          spellCheck={false}
          rows={3}
          placeholder="e.g. A bakery makes bread and cakes. Bread earns $3 and needs 1 hour of oven time; cakes earn $8 and need 3 hours. The oven runs at most 40 hours a week…"
          className="prompt-input relative block w-full resize-none overflow-hidden bg-transparent text-ink placeholder:text-ink-3 focus:outline-none"
        />
      </div>

      {customBlocked && (
        <p className="mt-2 flex items-start gap-1.5 text-xs leading-relaxed text-warning">
          <Info className="mt-px size-3.5 shrink-0" aria-hidden />
          {config?.demo_mode
            ? 'Demo mode formulates only the example prompts below; your own text needs the backend running with an API key.'
            : 'No Anthropic API key is configured on the backend, so only the example prompts below can be formulated.'}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2.5">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <span className="shrink-0 text-xs text-ink-3">Try:</span>
          <div className="flex min-w-0 gap-1.5 overflow-x-auto pb-0.5 [mask-image:linear-gradient(to_right,black_92%,transparent)]">
            {chips.map((ex) => {
              const active = activePrompt === normalizePrompt(ex.prompt)
              return (
                <button
                  key={ex.id}
                  type="button"
                  disabled={busy}
                  aria-pressed={active}
                  onClick={() => void loadExample(ex.id)}
                  title={ex.recorded ? `${ex.prompt}\n\nReplays a recorded answer.` : ex.prompt}
                  className={cn(
                    'h-7 shrink-0 rounded-full border px-3 text-xs whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-60',
                    active
                      ? 'border-accent/50 bg-accent-soft text-accent-strong'
                      : 'border-line-strong text-ink-2 hover:border-white/20 hover:bg-white/[0.04] hover:text-ink',
                  )}
                >
                  {ex.title}
                </button>
              )
            })}
            {examples.length > chips.length && (
              <a
                href="#/benchmarks"
                title={`See all ${examples.length} benchmark problems`}
                className="inline-flex h-7 shrink-0 items-center gap-1 rounded-full px-2 text-xs whitespace-nowrap text-ink-3 transition-colors hover:text-ink"
              >
                {examples.length - chips.length} more
                <ArrowRight className="size-3" aria-hidden />
              </a>
            )}
          </div>
        </div>
        <div className="flex items-center gap-3">
          {prompt.length > maxChars * 0.8 && (
            <span className="text-2xs text-ink-3 tabular-nums">
              {prompt.length.toLocaleString()} / {maxChars.toLocaleString()}
            </span>
          )}
          {phase === 'formulating' && (
            <Button variant="ghost" onClick={cancelFormulation} title="Cancel (Esc)">
              Cancel
            </Button>
          )}
          <Button
            variant="primary"
            onClick={() => void submit()}
            disabled={busy || !prompt.trim()}
            icon={
              busy ? (
                <LoaderCircle className="size-4 animate-spin" />
              ) : (
                <Sparkles className="size-4" />
              )
            }
          >
            {phase === 'formulating' ? 'Formulating…' : busy ? 'Solving…' : 'Formulate & solve'}
            {!busy && (
              <span className="ml-1 hidden items-center gap-0.5 sm:inline-flex" aria-hidden>
                <Kbd className="border-white/25 bg-white/10 text-white/80">{MOD_KEY}</Kbd>
                <Kbd className="border-white/25 bg-white/10 text-white/80">
                  <CornerDownLeft className="size-2.5" />
                </Kbd>
              </span>
            )}
          </Button>
        </div>
      </div>

      {steps.length > 0 && busy && <Steps steps={steps} />}
    </section>
  )
}

function Steps({ steps }: { steps: ProgressStep[] }) {
  return (
    <ol
      className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-line pt-3"
      aria-label="Progress"
    >
      {steps.map((s) => (
        <li
          key={s.id}
          className={cn(
            'flex items-center gap-1.5 text-xs transition-colors',
            s.state === 'pending' && 'text-ink-3',
            s.state === 'active' && 'text-ink',
            s.state === 'done' && 'text-ink-2',
            s.state === 'error' && 'text-critical-text',
          )}
        >
          {s.state === 'active' && <LoaderCircle className="size-3.5 animate-spin text-accent" />}
          {s.state === 'done' && <Check className="size-3.5 text-good-text" />}
          {s.state === 'pending' && <span className="mx-1 size-1.5 rounded-full bg-ink-3/60" />}
          {s.state === 'error' && <CircleX className="size-3.5" />}
          {s.label}
          {s.state === 'active' && '…'}
        </li>
      ))}
    </ol>
  )
}
