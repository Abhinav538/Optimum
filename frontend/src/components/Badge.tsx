import type { ReactNode } from 'react'

import { cn } from '../lib/cn'

export type Tone = 'neutral' | 'accent' | 'good' | 'warning' | 'serious' | 'critical'

const TONES: Record<Tone, string> = {
  neutral: 'border-line-strong bg-white/[0.04] text-ink-2',
  accent: 'border-accent/30 bg-accent-soft text-accent-strong',
  good: 'border-good/30 bg-good/10 text-good-text',
  warning: 'border-warning/30 bg-warning/10 text-warning',
  serious: 'border-serious/30 bg-serious/10 text-serious',
  critical: 'border-critical/40 bg-critical/10 text-critical-text',
}

interface BadgeProps {
  tone?: Tone
  icon?: ReactNode
  children: ReactNode
  className?: string
  title?: string
}

export function Badge({ tone = 'neutral', icon, children, className, title }: BadgeProps) {
  return (
    <span
      title={title}
      className={cn(
        'inline-flex h-5.5 shrink-0 items-center gap-1 rounded-full border px-2 text-2xs font-medium whitespace-nowrap',
        TONES[tone],
        className,
      )}
    >
      {icon}
      {children}
    </span>
  )
}
