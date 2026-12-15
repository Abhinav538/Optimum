import type { ReactNode } from 'react'

import { cn } from '../lib/cn'

interface SegmentedProps<T extends string> {
  value: T
  onChange(value: T): void
  options: { value: T; label: ReactNode; count?: number }[]
  label: string
  className?: string
  /** Stretch to the container, with equal-width tabs. */
  fullWidth?: boolean
}

/** Compact tab strip (ARIA tablist) used inside cards. */
export function Segmented<T extends string>({
  value,
  onChange,
  options,
  label,
  className,
  fullWidth = false,
}: SegmentedProps<T>) {
  return (
    <div
      role="tablist"
      aria-label={label}
      className={cn(
        fullWidth ? 'flex w-full' : 'inline-flex',
        'rounded-lg border border-line bg-sunken p-0.5',
        className,
      )}
    >
      {options.map((o) => {
        const active = o.value === value
        return (
          <button
            key={o.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(o.value)}
            className={cn(
              'inline-flex h-6.5 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors',
              fullWidth && 'flex-1 justify-center',
              active
                ? 'bg-raised text-ink shadow-sm shadow-black/40'
                : 'text-ink-3 hover:text-ink-2',
            )}
          >
            {o.label}
            {o.count !== undefined && (
              <span className={cn('tabular-nums', active ? 'text-ink-2' : 'text-ink-3')}>
                {o.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
