import { ChevronDown } from 'lucide-react'
import type { SelectHTMLAttributes } from 'react'

import { cn } from '../lib/cn'

interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  options: { value: string; label: string; disabled?: boolean }[]
}

export function Select({ options, className, ...rest }: SelectProps) {
  return (
    <div className={cn('relative inline-flex', className)}>
      <select
        className="h-8 w-full cursor-pointer appearance-none rounded-lg border border-line-strong bg-raised pr-8 pl-2.5 text-xs font-medium text-ink transition-colors hover:border-white/20 disabled:cursor-not-allowed disabled:text-ink-3"
        {...rest}
      >
        {options.map((o) => (
          <option key={o.value} value={o.value} disabled={o.disabled}>
            {o.label}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute top-1/2 right-2.5 size-3.5 -translate-y-1/2 text-ink-3" />
    </div>
  )
}
