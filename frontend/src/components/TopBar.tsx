import { cn } from '../lib/cn'
import { useStudio } from '../features/studio/store'
import { Badge } from './Badge'

export type Route = 'studio' | 'benchmarks'

const NAV: { route: Route; href: string; label: string }[] = [
  { route: 'studio', href: '#/', label: 'Studio' },
  { route: 'benchmarks', href: '#/benchmarks', label: 'Benchmarks' },
]

function Logo() {
  return (
    <svg viewBox="0 0 32 32" className="size-6" aria-hidden>
      <rect width="32" height="32" rx="7" fill="#18181c" />
      <path
        d="M7 24 L7 8 L25 24 Z"
        fill="#8b7cf6"
        fillOpacity=".28"
        stroke="#8b7cf6"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <circle cx="13" cy="18" r="3" fill="#ededed" />
    </svg>
  )
}

export function TopBar({ route }: { route: Route }) {
  const config = useStudio((s) => s.config)
  return (
    <header className="sticky top-0 z-30 border-b border-line bg-page/85 backdrop-blur">
      <div className="mx-auto flex h-13 max-w-[1760px] items-center gap-6 px-4 sm:px-6">
        <a href="#/" className="flex items-center gap-2.5">
          <Logo />
          <span className="text-[15px] font-semibold tracking-tight text-ink">Optimum</span>
        </a>
        <nav className="flex items-center gap-1" aria-label="Main">
          {NAV.map((n) => (
            <a
              key={n.route}
              href={n.href}
              aria-current={route === n.route ? 'page' : undefined}
              className={cn(
                'rounded-md px-2.5 py-1.5 text-[13px] font-medium transition-colors',
                route === n.route ? 'bg-white/[0.07] text-ink' : 'text-ink-2 hover:text-ink',
              )}
            >
              {n.label}
            </a>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-2">
          {config?.demo_mode && (
            <Badge
              tone="accent"
              title="The example prompts replay recorded answers; no API key is used"
            >
              Demo mode
            </Badge>
          )}
          {config && !config.demo_mode && !config.llm_available && (
            <Badge
              tone="warning"
              title="No ANTHROPIC_API_KEY on the backend: the example prompts still work"
            >
              No API key
            </Badge>
          )}
          {config && (
            <span className="hidden text-2xs text-ink-3 sm:inline">v{config.version}</span>
          )}
        </div>
      </div>
    </header>
  )
}
