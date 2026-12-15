import { CircleAlert, X } from 'lucide-react'

import { useStudio } from './store'

export function ErrorBanner() {
  const error = useStudio((s) => s.error)
  const dismiss = useStudio((s) => s.dismissError)
  if (!error) return null
  return (
    <div
      role="alert"
      className="flex animate-fade-in items-start gap-3 rounded-xl border border-critical/40 bg-critical/[0.07] px-4 py-3"
    >
      <CircleAlert className="mt-0.5 size-4 shrink-0 text-critical-text" />
      <div className="min-w-0 flex-1 text-sm">
        <p className="font-medium text-ink">{error.title}</p>
        <p className="mt-0.5 text-xs leading-relaxed text-ink-2">{error.message}</p>
      </div>
      <button
        type="button"
        aria-label="Dismiss error"
        onClick={dismiss}
        className="rounded p-1 text-ink-3 transition-colors hover:bg-white/[0.06] hover:text-ink"
      >
        <X className="size-3.5" />
      </button>
    </div>
  )
}
