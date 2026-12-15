import { RefreshCw, ServerOff } from 'lucide-react'
import { useEffect, useSyncExternalStore } from 'react'

import { Button } from './components/Button'
import { Toaster } from './components/Toaster'
import { TopBar, type Route } from './components/TopBar'
import { BenchmarksPage } from './features/benchmarks/BenchmarksPage'
import { StudioPage } from './features/studio/StudioPage'
import { useStudio } from './features/studio/store'

function subscribeHash(onChange: () => void) {
  window.addEventListener('hashchange', onChange)
  return () => window.removeEventListener('hashchange', onChange)
}

function useRoute(): Route {
  const hash = useSyncExternalStore(subscribeHash, () => window.location.hash)
  return hash.startsWith('#/benchmarks') ? 'benchmarks' : 'studio'
}

function BootError() {
  const bootError = useStudio((s) => s.bootError)
  const init = useStudio((s) => s.init)
  if (!bootError) return null
  return (
    <div className="mx-auto mt-6 max-w-xl px-4">
      <div className="rounded-xl border border-critical/40 bg-critical/[0.06] p-5">
        <div className="flex items-start gap-3">
          <ServerOff className="mt-0.5 size-5 shrink-0 text-critical-text" />
          <div className="min-w-0 flex-1">
            <h1 className="text-sm font-semibold text-ink">{bootError.title}</h1>
            <p className="mt-1 text-xs leading-relaxed text-ink-2">{bootError.message}</p>
            <pre className="mt-3 overflow-x-auto rounded-lg border border-line bg-sunken px-3 py-2 font-mono text-2xs text-ink-2">
              cd backend && .venv/bin/uvicorn app.main:app --port 8000
            </pre>
            <Button
              size="sm"
              className="mt-3"
              icon={<RefreshCw className="size-3.5" />}
              onClick={() => void init()}
            >
              Retry
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}

export default function App() {
  const route = useRoute()
  const init = useStudio((s) => s.init)
  const bootError = useStudio((s) => s.bootError)

  useEffect(() => {
    void init()
  }, [init])

  return (
    <div className="min-h-dvh">
      <TopBar route={route} />
      <main>
        {bootError ? <BootError /> : route === 'benchmarks' ? <BenchmarksPage /> : <StudioPage />}
      </main>
      <Toaster />
    </div>
  )
}
