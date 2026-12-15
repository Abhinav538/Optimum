import type { ReactNode } from 'react'

import { cn } from '../lib/cn'

export function Kbd({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <kbd
      className={cn(
        'inline-flex h-4.5 min-w-4.5 items-center justify-center rounded border border-white/15 bg-white/[0.06] px-1 font-sans text-[10px] font-medium opacity-80',
        className,
      )}
    >
      {children}
    </kbd>
  )
}
