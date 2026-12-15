import type { ReactNode } from 'react'

import { cn } from '../lib/cn'

interface EmptyStateProps {
  icon?: ReactNode
  title: ReactNode
  children?: ReactNode
  className?: string
  tone?: 'neutral' | 'critical'
}

export function EmptyState({
  icon,
  title,
  children,
  className,
  tone = 'neutral',
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed px-6 py-10 text-center',
        tone === 'critical' ? 'border-critical/30' : 'border-line-strong',
        className,
      )}
    >
      {icon && <div className="text-ink-3">{icon}</div>}
      <div className="text-sm font-medium text-ink">{title}</div>
      {children && <div className="max-w-sm text-xs leading-relaxed text-ink-2">{children}</div>}
    </div>
  )
}
