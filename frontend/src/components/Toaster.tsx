import { CircleAlert, CircleCheck, X } from 'lucide-react'

import { cn } from '../lib/cn'
import { useToasts } from './toast'

export function Toaster() {
  const toasts = useToasts((s) => s.toasts)
  const dismiss = useToasts((s) => s.dismiss)
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-80 flex-col items-end gap-2"
    >
      {toasts.map((t) => (
        <div
          key={t.id}
          role="status"
          className={cn(
            'pointer-events-auto flex w-full animate-slide-up items-center gap-2.5 rounded-lg border bg-raised/95 px-3 py-2.5 text-sm text-ink shadow-xl shadow-black/40 backdrop-blur',
            t.tone === 'critical' ? 'border-critical/40' : 'border-line-strong',
          )}
        >
          {t.tone === 'good' && <CircleCheck className="size-4 shrink-0 text-good-text" />}
          {t.tone === 'critical' && <CircleAlert className="size-4 shrink-0 text-critical-text" />}
          <span className="min-w-0 flex-1">{t.message}</span>
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => dismiss(t.id)}
            className="rounded p-0.5 text-ink-3 hover:text-ink"
          >
            <X className="size-3.5" />
          </button>
        </div>
      ))}
    </div>
  )
}
