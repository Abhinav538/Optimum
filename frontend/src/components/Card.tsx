import type { ReactNode } from 'react'

import { cn } from '../lib/cn'

interface CardProps {
  title?: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
  children: ReactNode
  className?: string
  bodyClassName?: string
  id?: string
}

export function Card({
  title,
  subtitle,
  actions,
  children,
  className,
  bodyClassName,
  id,
}: CardProps) {
  return (
    <section
      id={id}
      aria-label={typeof title === 'string' ? title : undefined}
      className={cn('min-w-0 rounded-xl border border-line bg-surface', className)}
    >
      {(title || actions) && (
        <header className="flex min-h-11 items-center justify-between gap-3 px-4 pt-3 pb-1.5">
          <div className="flex min-w-0 items-baseline gap-2">
            {title && (
              <h2 className="text-2xs font-semibold tracking-[0.08em] text-ink-2 uppercase">
                {title}
              </h2>
            )}
            {subtitle && (
              <span
                className="truncate text-xs text-ink-3"
                title={typeof subtitle === 'string' ? subtitle : undefined}
              >
                {subtitle}
              </span>
            )}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-1">{actions}</div>}
        </header>
      )}
      <div className={cn('px-4 pb-4', !title && !actions && 'pt-4', bodyClassName)}>{children}</div>
    </section>
  )
}
