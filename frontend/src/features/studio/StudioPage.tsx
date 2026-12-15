import { cn } from '../../lib/cn'
import { SensitivityCard } from '../analysis/SensitivityCard'
import { PlotCard } from '../plot/PlotCard'
import { ChecksCard } from './ChecksCard'
import { ErrorBanner } from './ErrorBanner'
import { FormulationCard } from './FormulationCard'
import { ModelDetailsCard } from './ModelDetailsCard'
import { NeedsInputCard } from './NeedsInputCard'
import { PromptPanel } from './PromptPanel'
import { ResultsCard } from './ResultsCard'
import { SlidersCard } from './SlidersCard'
import { useStudio } from './store'

export function StudioPage() {
  // While a new prompt is formulated the previous model stays on screen, dimmed.
  const stale = useStudio((s) => s.phase === 'formulating' && s.result !== null)
  return (
    <div className="mx-auto max-w-[1760px] space-y-4 px-4 py-4 sm:px-6">
      <PromptPanel />
      <ErrorBanner />
      <NeedsInputCard />
      <div
        className={cn('studio-grid transition-opacity duration-200', stale && 'opacity-50')}
        aria-busy={stale}
      >
        <div className="area-left min-w-0 space-y-4">
          <FormulationCard />
          <ModelDetailsCard />
        </div>
        <div className="area-center min-w-0 space-y-4">
          <PlotCard />
          <SlidersCard />
        </div>
        <div className="area-right min-w-0 space-y-4">
          <ResultsCard />
          <SensitivityCard />
          <ChecksCard />
        </div>
      </div>
    </div>
  )
}
