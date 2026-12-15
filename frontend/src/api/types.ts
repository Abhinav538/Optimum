/**
 * Types mirroring the backend's Pydantic models (backend/app). The JSON fixtures in
 * src/test/fixtures are real API responses, so the tests keep these honest.
 */

// ---------------------------------------------------------------------------------------------
// Model IR (backend/app/ir/schema.py). Optional fields have server-side defaults.

export type Domain = 'continuous' | 'integer' | 'binary'
export type ObjectiveSense = 'maximize' | 'minimize'
export type ConstraintSense = '<=' | '>=' | '=='

export interface SetDef {
  name: string
  label: string
  elements: string[]
}

export interface ParamEntry {
  key: string[]
  value: number
}

export interface Parameter {
  name: string
  label: string
  unit?: string | null
  index_sets?: string[]
  value?: number | null
  entries?: ParamEntry[]
  default?: number | null
  source_text?: string | null
}

export interface Variable {
  name: string
  label: string
  unit?: string | null
  index_sets?: string[]
  domain?: Domain
  lower_bound?: number | null
  upper_bound?: number | null
}

export interface Objective {
  sense: ObjectiveSense
  name: string
  unit?: string | null
  expression: string
}

export interface Constraint {
  id: string
  name: string
  forall?: string | null
  lhs: string
  sense: ConstraintSense
  rhs: string
  explanation?: string
  source_text?: string | null
}

export interface MissingInfo {
  param: string
  key?: string[]
  question: string
}

export interface ModelIR {
  ir_version?: '1.0'
  name: string
  summary?: string
  sets?: SetDef[]
  parameters?: Parameter[]
  variables: Variable[]
  objective: Objective
  constraints?: Constraint[]
  assumptions?: string[]
  missing_info?: MissingInfo[]
}

// ---------------------------------------------------------------------------------------------
// Validation (backend/app/ir/validate.py, issues.py)

export type Severity = 'error' | 'warning' | 'info'
export type ProblemClass = 'LP' | 'MILP' | 'IP' | 'BIP'

export interface Issue {
  severity: Severity
  code: string
  message: string
  path: string
  start: number | null
  end: number | null
  hint: string | null
}

export interface ModelStats {
  variables: number
  constraints: number
  integer_variables: number
  binary_variables: number
  nonzeros: number
  problem_class: ProblemClass
}

/** A number the description did not give; the user enters it before the model is solved. */
export interface NeededInput {
  param: string
  key: string[]
  label: string
  unit: string | null
  question: string
  /** The formulation asked for it (listed in missing_info) rather than leaving it blank. */
  flagged: boolean
}

export interface ValidationReport {
  ok: boolean
  issues: Issue[]
  stats: ModelStats | null
  needs_input: NeededInput[]
}

// ---------------------------------------------------------------------------------------------
// LaTeX (backend/app/ir/latex.py)

export interface LatexRow {
  kind: 'objective' | 'constraint' | 'domain' | 'legend'
  id: string | null
  label: string
  math: string
}

export interface LatexOutput {
  document: string
  rows: LatexRow[]
}

// ---------------------------------------------------------------------------------------------
// Solution (backend/app/pipeline.py)

export type SolveStatus =
  | 'optimal'
  | 'feasible'
  | 'infeasible'
  | 'unbounded'
  | 'infeasible_or_unbounded'
  | 'time_limit'
  | 'error'

export interface VariableValue {
  index: number
  name: string
  key: string[]
  label: string
  title: string
  unit: string | null
  domain: string
  value: number | null
}

export interface ConstraintValue {
  index: number
  id: string
  key: string[]
  label: string
  title: string
  sense: string
  rhs: number
  activity: number | null
  slack: number | null
  binding: boolean | null
}

export interface SolutionPayload {
  status: SolveStatus
  status_message: string
  objective: number | null
  objective_name: string
  objective_unit: string | null
  sense: ObjectiveSense
  solver_id: string
  solver_name: string
  selection_reason: string
  solve_time_ms: number
  mip_gap: number | null
  best_bound: number | null
  problem_class: ProblemClass
  variables: VariableValue[]
  constraints: ConstraintValue[]
  notes: string[]
}

// ---------------------------------------------------------------------------------------------
// Plot (backend/app/analysis/geometry.py, pipeline.py)

export type Point = [number, number]

export interface Axis {
  var_index: number
  label: string
  title: string
  unit: string | null
  integer: boolean
}

export interface Viewport {
  xmin: number
  xmax: number
  ymin: number
  ymax: number
}

export interface PlotLine {
  kind: 'constraint' | 'bound'
  row_index: number | null
  constraint_id: string | null
  label: string
  a: Point
  b: number
  sense: string
  segment: Point[] | null
  binding: boolean
}

export interface Vertex {
  x: number
  y: number
  objective: number
  lines: string[]
}

export interface ObjectiveLine {
  coefficients: Point
  value: number | null
  segment: Point[] | null
}

export interface Lattice {
  points: Point[]
  step: number
}

export interface FixedValue {
  label: string
  title: string
  value: number
}

export interface Region2D {
  x: Axis
  y: Axis
  viewport: Viewport
  lines: PlotLine[]
  polygon: Point[]
  region: 'bounded' | 'unbounded' | 'empty'
  vertices: Vertex[]
  optimum: Point | null
  objective: ObjectiveLine
  lattice: Lattice | null
  fixed: FixedValue[]
}

export interface BarItem {
  label: string
  title: string
  value: number
  /** Variable name ("ship"); instances of an indexed variable share it. */
  name: string
  /** Index elements, e.g. ["Seattle", "Chicago"]; empty for scalar variables. */
  key: string[]
}

export interface UtilizationItem {
  row_index: number
  constraint_id: string
  key: string[]
  label: string
  title: string
  /** The row as the solver sees it: activity <sense> rhs. */
  activity: number
  rhs: number
  /** The row with each term on the side where it counts positively (7,000 ≤ 9,000, not −2,000 ≤ 0). */
  left: number
  right: number
  sense: string
  /** left / right for ≤ rows, right / left for ≥ rows; null when that would divide by zero. */
  ratio: number | null
  binding: boolean
}

export interface PlotPayload {
  kind: 'region' | 'bars'
  region: Region2D | null
  variables: BarItem[]
  utilization: UtilizationItem[]
  axes_options: BarItem[]
  axes: string[] | null
}

// ---------------------------------------------------------------------------------------------
// Sliders (backend/app/analysis/tunables.py)

export interface ParamTarget {
  type: 'param'
  param: string
  key: string[]
}

export interface LiteralTarget {
  type: 'literal'
  path: string
  start: number
  end: number
}

export interface Tunable {
  id: string
  kind: 'rhs' | 'objective'
  label: string
  unit: string | null
  value: number
  original: number
  min: number
  max: number
  step: number
  integer: boolean
  target: ParamTarget | LiteralTarget
  constraint_ids: string[]
}

// ---------------------------------------------------------------------------------------------
// Endpoints

export type SolverChoice = 'auto' | 'highs' | 'glop' | 'cpsat'

export interface ExplainRequest {
  ir: ModelIR
  overrides?: Record<string, number>
  solver?: SolverChoice
}

/** A few sentences about a result; every number in `text` appears in the solver's output. */
export interface Explanation {
  topic: 'solution' | 'diagnosis'
  text: string
  /** live: written just now; `solver`: the AI's answer cited numbers the solver did not report,
   * so `text` is the solver's own summary and `note` says why. */
  source: 'live' | 'recorded' | 'solver'
  model: string | null
  attempts: number
  elapsed_ms: number | null
  recorded_at: string | null
  note: string | null
  facts_hash: string
}

export interface SolveRequest {
  ir: ModelIR
  overrides?: Record<string, number>
  solver?: SolverChoice
  time_limit?: number
  plot_axes?: string[] | null
  plot_viewport?: Viewport | null
  source_text?: string | null
}

// ---------------------------------------------------------------------------------------------
// Analyses (backend/app/analysis/sensitivity.py, diagnosis.py)

export interface RowSensitivity {
  index: number
  id: string
  key: string[]
  label: string
  title: string
  expression: string
  sense: string
  /** The limit as the user sees it (the slider's value when the row is linked to one). */
  rhs: number
  activity: number
  slack: number
  binding: boolean
  /** Objective change per unit increase of the limit. */
  shadow_price: number
  /** The shadow price holds while the limit stays in [rhs_lower, rhs_upper]; null = no limit. */
  rhs_lower: number | null
  rhs_upper: number | null
  unit: string | null
  tunable_id: string | null
}

export interface VariableSensitivity {
  index: number
  name: string
  key: string[]
  label: string
  title: string
  unit: string | null
  value: number
  cost: number
  /** Objective change per unit the variable is forced away from its bound. */
  reduced_cost: number
  /** The plan stays optimal while the objective coefficient is in [cost_lower, cost_upper]. */
  cost_lower: number | null
  cost_upper: number | null
  basic: boolean
  fixed: boolean
}

export interface SensitivityReport {
  /** lp: exact; lp_relaxation: integrality dropped; fixed_integer: integer decisions fixed. */
  method: 'lp' | 'lp_relaxation' | 'fixed_integer'
  note: string
  objective: number
  objective_unit: string | null
  degenerate: boolean
  rows: RowSensitivity[]
  variables: VariableSensitivity[]
  truncated: boolean
}

export interface ConflictRow {
  index: number
  id: string
  key: string[]
  label: string
  title: string
  expression: string
  sense: string
  rhs: number
  unit: string | null
  tunable_id: string | null
  source_text: string | null
}

export interface Fix {
  index: number
  id: string
  label: string
  title: string
  sense: string
  current: number
  required: number
  change: number
  relative: number | null
  unit: string | null
  /** Move this slider to `required` to apply the fix. */
  tunable_id: string | null
  text: string
}

export interface RayStep {
  index: number
  label: string
  title: string
  unit: string | null
  step: number
}

export interface Diagnosis {
  kind: 'infeasible' | 'unbounded'
  summary: string
  conflict: ConflictRow[]
  conflict_complete: boolean
  /** Each one alone makes the model feasible, smallest relative change first. */
  fixes: Fix[]
  /** Changes that work together when no single one is enough. */
  combined_fix: Fix[]
  ray: RayStep[]
  objective_rate: number | null
  notes: string[]
}

export interface ModelResult {
  ir: ModelIR | null
  validation: ValidationReport
  latex: LatexOutput | null
  solution: SolutionPayload | null
  sensitivity: SensitivityReport | null
  diagnosis: Diagnosis | null
  plot: PlotPayload | null
  tunables: Tunable[]
  ignored_overrides: string[]
}

export interface SolverInfo {
  id: string
  name: string
  available: boolean
  handles: ProblemClass[]
  description: string
}

/** How "Explain this result" works here: any result, recorded ones only, or not at all. */
export type ExplanationsMode = 'live' | 'recorded' | 'off'

export interface AppConfig {
  version: string
  demo_mode: boolean
  llm_configured: boolean
  /** Free-form prompts can be formulated live (a key is configured and demo mode is off). */
  llm_available: boolean
  explanations: ExplanationsMode
  model: string
  solvers: SolverInfo[]
  limits: {
    max_variables: number
    max_constraints: number
    default_time_limit_s: number
    max_time_limit_s: number
    max_prompt_chars: number
  }
}

export interface ExampleSummary {
  id: string
  title: string
  category: string
  tags: string[]
  prompt: string
  /** A recorded AI formulation is served for this prompt. */
  recorded: boolean
}

export interface ExpectedResult {
  status: 'optimal' | 'infeasible' | 'unbounded'
  objective: number | null
  values: Record<string, number>
  reference: string
  needs_input: string[]
  inputs: number[]
}

export interface BenchmarkProblem extends ExampleSummary {
  expected: ExpectedResult
  ir: ModelIR
}

// ---------------------------------------------------------------------------------------------
// Benchmark suite (backend/app/api/benchmarks.py): GET /api/benchmarks, POST .../{id}/check

export interface BenchmarkExpectation {
  status: ExpectedResult['status']
  objective: number | null
  objective_name: string
  objective_unit: string | null
  sense: 'maximize' | 'minimize'
  /** Where the known optimum comes from (a textbook, an exhaustive check...). */
  reference: string
  /** Parameters the prompt leaves out on purpose: a correct model asks for them. */
  needs_input: string[]
}

export interface ModelSize {
  problem_class: ProblemClass
  variables: number
  constraints: number
}

export interface RecordingSummary {
  model: string
  recorded_at: string
  attempts: number
  elapsed_ms: number
  output_tokens: number | null
}

export interface BenchmarkSummary {
  id: string
  title: string
  category: string
  tags: string[]
  prompt: string
  expected: BenchmarkExpectation
  /** The model as it is solved (with any asked-for numbers entered); null if it cannot be built. */
  size: ModelSize | null
  /** The AI's recorded answer for this prompt, if one was saved. */
  recording: RecordingSummary | null
}

/** reference: the benchmark's model; recorded: the AI's saved answer; model: the `ir` sent. */
export type CheckSource = 'reference' | 'recorded' | 'model'

export interface CheckRequest {
  source: CheckSource
  ir?: ModelIR
}

export interface CheckResponse {
  id: string
  source: CheckSource
  ok: boolean
  detail: string
  status: string | null
  objective: number | null
  solver: string | null
  solve_time_ms: number | null
  recording: RecordingSummary | null
}

// ---------------------------------------------------------------------------------------------
// Formulation stream (backend/app/llm/formulate.py): POST /api/formulate, one JSON object per line

export type FormulateStep = 'read' | 'data' | 'variables' | 'constraints' | 'validate'

export interface FormulationSource {
  /** live: formulated just now; recorded: a saved AI answer; gold: benchmark reference. */
  kind: 'live' | 'recorded' | 'gold'
  model: string | null
  attempts: number
  elapsed_ms: number | null
  recorded_at: string | null
  usage: Record<string, number>
  example_id: string | null
}

export interface FormulateStatusEvent {
  type: 'status'
  step: FormulateStep
  label: string
}

export interface FormulateResultEvent {
  type: 'result'
  ir: ModelIR
  validation: ValidationReport
  source: FormulationSource
  notes: string[]
  repaired_issues: Issue[]
}

export interface FormulateErrorEvent {
  type: 'error'
  code: string
  message: string
}

export interface FormulatePingEvent {
  type: 'ping'
}

export type FormulateEvent =
  FormulateStatusEvent | FormulateResultEvent | FormulateErrorEvent | FormulatePingEvent
