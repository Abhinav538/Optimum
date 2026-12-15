import type { AppConfig, BenchmarkProblem, FormulateEvent, ModelResult } from '../api/types'
import infeasibleProductionResult from './fixtures/infeasible_production_result.json'
import missingLaborResult from './fixtures/missing_labor_result.json'
import productMixExample from './fixtures/product_mix_example.json'
import productMixFormulate from './fixtures/product_mix_formulate.json'
import productMixResult from './fixtures/product_mix_result.json'
import unboundedPromotionResult from './fixtures/unbounded_promotion_result.json'

/** Real API responses for the reference example (see backend/scripts/export_frontend_fixtures.py). */
export const PRODUCT_MIX_RESULT = productMixResult as unknown as ModelResult
export const PRODUCT_MIX_EXAMPLE = productMixExample as unknown as BenchmarkProblem
/** The /api/formulate stream for the reference prompt (pings removed). */
export const PRODUCT_MIX_FORMULATE = productMixFormulate as unknown as FormulateEvent[]
/** The reference problem with the labor limit left out: solved only after the user enters it. */
export const MISSING_LABOR_RESULT = missingLaborResult as unknown as ModelResult
/** Contracts that need more carpentry hours than exist: diagnosed with an IIS and fixes. */
export const INFEASIBLE_RESULT = infeasibleProductionResult as unknown as ModelResult
/** Nothing caps cake sales: diagnosed with a ray of unlimited improvement. */
export const UNBOUNDED_RESULT = unboundedPromotionResult as unknown as ModelResult

export function clone<T>(value: T): T {
  return structuredClone(value)
}

/** /api/config as a backend without an API key reports it. */
export function appConfig(overrides: Partial<AppConfig> = {}): AppConfig {
  return {
    version: '0.1.0',
    demo_mode: false,
    llm_configured: false,
    llm_available: false,
    explanations: 'off',
    model: 'claude-opus-5-5',
    solvers: [
      { id: 'highs', name: 'HiGHS', available: true, handles: ['LP', 'MILP'], description: '' },
    ],
    limits: {
      max_variables: 5000,
      max_constraints: 5000,
      default_time_limit_s: 10,
      max_time_limit_s: 30,
      max_prompt_chars: 4000,
    },
    ...overrides,
  }
}
