import { MessageCircleQuestion, Play } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'

import type { NeededInput } from '../../api/types'
import { Badge } from '../../components/Badge'
import { Button } from '../../components/Button'
import { Card } from '../../components/Card'
import { cn } from '../../lib/cn'
import { pluralize } from '../../lib/format'
import { useNeededInputs } from './hooks'
import { inputKey, parseInput } from './inputs'
import { useStudio } from './store'

/**
 * Numbers the description did not give. The formulation leaves them blank instead of guessing
 * (the server also discards any value the AI filled in for a number it flagged as missing), and
 * the model is solved only once the user has typed them in.
 */
export function NeedsInputCard() {
  const needed = useNeededInputs()
  const formulating = useStudio((s) => s.phase === 'formulating')
  if (needed.length === 0 || formulating) return null
  // A new set of questions (a different model) starts from empty fields.
  return <NeedsInputForm key={needed.map(inputKey).join('|')} needed={needed} />
}

function NeedsInputForm({ needed }: { needed: NeededInput[] }) {
  const provideInputs = useStudio((s) => s.provideInputs)
  const busy = useStudio((s) => s.phase === 'formulating' || s.phase === 'solving')
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [submitted, setSubmitted] = useState(false)
  const baseId = useId()

  const fields = needed.map((input) => {
    const key = inputKey(input)
    const text = draft[key] ?? ''
    return { input, key, text, value: parseInput(text) }
  })
  const one = needed.length === 1

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    setSubmitted(true)
    if (busy || fields.some((f) => f.value === null)) return
    provideInputs(Object.fromEntries(fields.map((f) => [f.key, f.value as number])))
  }

  return (
    <Card
      title="Missing information"
      actions={<Badge tone="accent">{pluralize(needed.length, 'number')} needed</Badge>}
      className="animate-fade-in border-accent/35"
    >
      <form onSubmit={onSubmit} noValidate aria-label="Missing numbers">
        <p className="flex gap-2 text-xs leading-relaxed text-ink-2">
          <MessageCircleQuestion className="mt-px size-4 shrink-0 text-accent" aria-hidden />
          <span>
            The description doesn&apos;t give {one ? 'this number' : 'these numbers'}, so{' '}
            {one ? 'it was' : 'they were'} left blank rather than guessed. Enter{' '}
            {one ? 'it' : 'them'} to solve; the formulation shows where{' '}
            {one ? 'it goes' : 'each goes'}.
          </span>
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-x-4 gap-y-3">
          {fields.map(({ input, key, text, value }, i) => {
            const id = `${baseId}-${i}`
            const invalid = (submitted || text.trim() !== '') && value === null
            return (
              <div key={key} className="w-full max-w-sm min-w-56 flex-1">
                <label htmlFor={id} className="block text-sm text-ink">
                  {input.question}
                </label>
                <div
                  className={cn(
                    'mt-1.5 flex h-9 items-center rounded-lg border bg-sunken px-3 transition-colors focus-within:border-accent/60',
                    invalid ? 'border-critical/60' : 'border-line-strong',
                  )}
                >
                  <input
                    id={id}
                    value={text}
                    onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))}
                    inputMode="decimal"
                    autoComplete="off"
                    spellCheck={false}
                    autoFocus={i === 0}
                    placeholder="Enter a number"
                    aria-invalid={invalid}
                    aria-describedby={`${id}-hint`}
                    className="min-w-0 flex-1 bg-transparent text-sm text-ink tabular-nums placeholder:text-ink-3 focus:outline-none"
                  />
                  {input.unit && (
                    <span className="ml-2 shrink-0 text-xs text-ink-3">{input.unit}</span>
                  )}
                </div>
                <p
                  id={`${id}-hint`}
                  className={cn('mt-1 text-2xs', invalid ? 'text-critical-text' : 'text-ink-3')}
                >
                  {invalid ? (
                    'Enter a number, such as 160 or 2.5.'
                  ) : (
                    <>
                      {input.label} · <span className="font-mono">{key}</span>
                    </>
                  )}
                </p>
              </div>
            )
          })}
          <Button
            type="submit"
            variant="primary"
            disabled={busy}
            icon={<Play className="size-3.5" />}
            className="sm:mb-5"
          >
            Solve
          </Button>
        </div>
      </form>
    </Card>
  )
}
