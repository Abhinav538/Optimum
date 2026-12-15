# Optimum

**Describe an optimization problem in plain English. Get the math, the optimal plan, and a picture of why it is optimal.**

Optimum is a small IDE for linear and integer optimization. Claude turns a description into a structured model. The backend checks that model, solves it with HiGHS or OR-Tools, and explains the answer using only the solver's own numbers. Every constraint appears as LaTeX and in plain English, linked to the words it came from. Two-variable problems get an interactive feasible region, and every limit and price gets a slider that re-solves as you drag.

![Optimum solving the product-mix example: formulation, feasible region, sliders, result and sensitivity](docs/studio.png)

## What it does

| | |
|---|---|
| **English → model** | Claude writes the model as schema-constrained JSON, never as code, and the server turns it into the model IR. The Studio page renders it as LaTeX, explains each constraint, and highlights the phrase in your description that each number and constraint came from. |
| **No invented numbers** | If the description leaves a number out ("labor hours are limited"), the model asks for it in a highlighted field. Any value Claude suggests for a missing number is removed in code before anyone sees it. |
| **Solvers** | HiGHS through Pyomo by default; OR-Tools GLOP for LPs and CP-SAT for pure integer models on request. *Auto* picks by problem class and says why. Status, solve time and MIP gap are always shown. |
| **What if?** | Sliders for every limit and objective coefficient re-solve while you drag (at most every 150 ms). With two variables, the feasible region, objective line and optimum move with them. |
| **Sensitivity** | Shadow prices with the range over which they hold, reduced costs and objective ranging. Integer models get the numbers of a related LP, and the card says which one. |
| **Infeasible or unbounded** | The smallest set of constraints that conflict (elastic relaxation, then a deletion filter) and the smallest single change that fixes it, applied with one click. For an unbounded model, the direction in which the objective grows without limit. |
| **Exports** | `POST /api/export` returns standalone Pyomo and OR-Tools scripts for a model, with any slider values applied. |
| **Benchmarks** | 15 classic problems with known optima, checked in CI. Claude's recorded formulations reach all 15, and a runner grades new ones from the browser or the command line. |

## Try the reference example

> Maximize factory profit when Product A earns \$40 and Product B earns \$30 per unit. Product A requires two labor hours and Product B requires one. We can make at most 100 units total and have 160 labor hours.

Optimum formulates

```math
\max Z = 40x + 30y \quad \text{subject to} \quad x + y \le 100, \quad 2x + y \le 160, \quad x, y \in \mathbb{Z}_{\ge 0}
```

and finds x = 60, y = 40 for a profit of \$3,600. Drag *Production capacity* or *Available labor* and the shaded region, the optimum and the result cards follow. The *Missing number* example leaves the labor limit out: the Studio asks how many labor hours there are instead of guessing.

## How it works

```mermaid
flowchart LR
    prompt["English description"] --> claude["Claude<br/>structured output"]
    claude -- "JSON, converted to the IR" --> validator["Validator<br/>names · linearity · units<br/>data · source text"]
    validator -- "errors (one repair turn)" --> claude
    validator --> ir[("Model IR")]
    ir --> highs["Pyomo + HiGHS"]
    ir --> ortools["OR-Tools<br/>GLOP · CP-SAT"]
    ir --> latex["LaTeX"]
    ir --> scripts["Standalone scripts<br/>Pyomo · OR-Tools"]
    highs --> analysis["Analysis<br/>sensitivity · conflicts<br/>rays · geometry"]
    ortools --> analysis
    analysis --> ui["Studio"]
    analysis -- "facts digest" --> explain["Claude<br/>explanation"]
    explain -- "every number checked" --> ui
```

1. **Formulate** (`POST /api/formulate`, streamed as NDJSON). Claude (`ANTHROPIC_MODEL`, default `claude-opus-5-5`) answers with structured output: JSON constrained to a slightly simpler form of the IR (`app/llm/schema.py`), which the server converts to the IR. The simpler form has just two nullable fields, because the API compiles the schema into a grammar and rejected the IR's own schema, with ten, as too large. If the validator finds blocking errors, they go back to Claude once as a repair turn. The browser shows each step as it happens.
2. **Validate** (`app/ir`). Every name must resolve and every expression must be linear. Units must agree (hours cannot be added to dollars), indexed data must be complete, and each `source_text` must appear in the description. Model size is counted before anything is built.
3. **Solve** (`POST /api/solve`). The IR is compiled into rows and solved with a time limit by HiGHS through Pyomo, or by OR-Tools. The result carries the plan, sensitivity, a diagnosis for infeasible and unbounded models, and the geometry for the plot.
4. **Explain** (`POST /api/explain`). Claude gets a short digest of the solver's numbers, never the model to solve. If its answer cites a number that is not in the digest, Claude gets one retry; after that the solver's own summary is shown instead.

### Why an IR instead of LLM-written code

The obvious design is to ask the model for Pyomo code and run it. Optimum never executes anything that Claude or a user writes:

- **Nothing to run.** The IR is data. Expressions use a small linear language (`sum(j in Markets: ship[i,j])`, indexing, lags such as `inv[t-1]`, quoted literals). A hand-written parser (`app/ir/expr.py`) reads it; there is no `eval` or `exec` on the server.
- **Checked before solving.** The validator's messages are precise (an unknown name, a term measured in hours added to one in dollars), so Claude can repair its own answer, and the Studio's Checks card lists them.
- **Bounded.** Variable and constraint counts are checked before the model is built, solves have a time limit, and requests and prompts have size limits.
- **One source of truth.** The solver, the LaTeX, the explanations, the sliders and the exported scripts all come from the same IR, so they cannot disagree.
- **Missing data is explicit.** `missing_info` is part of the schema: the model names the missing number and the question to ask.

A constraint in the IR:

```json
{
  "id": "supply_limit",
  "name": "Plant supply",
  "forall": "i in Plants",
  "lhs": "sum(j in Markets: ship[i,j])",
  "sense": "<=",
  "rhs": "supply[i]",
  "explanation": "Each plant cannot ship more cases than it has available.",
  "source_text": "Seattle can supply up to 350 cases and San Diego up to 600 cases"
}
```

The exported scripts (`POST /api/export`) are text for you to run; the server never runs them. Generated names and strings are escaped, and the tests run every exported script in a fresh interpreter (`python -I`) to check that it reproduces the app's optimum.

## Run it locally

You need Python 3.11+ and Node 20+ (22 recommended).

```bash
make setup      # backend/.venv, npm ci, and backend/.env from the example
make backend    # API on http://127.0.0.1:8000
make frontend   # in a second terminal: open http://127.0.0.1:5173
```

Or by hand:

```bash
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env              # add ANTHROPIC_API_KEY to formulate your own prompts
uvicorn app.main:app --reload

cd frontend                       # in a second terminal
npm ci
npm run dev                       # Vite proxies /api to the backend
```

**Without an API key**, the example prompts still work: they replay Claude's recorded answers, and *Explain this result* replays its recorded explanations of them. Everything after formulation runs locally: solving, sliders, sensitivity and diagnosis. Your own prompts need a key from the [Claude Console](https://console.anthropic.com/). The key lives only in `backend/.env`; the browser never sees it.

**With Docker:** `docker compose up --build`, then open http://localhost:8080.

## Configuration

Backend settings live in `backend/.env`; environment variables take precedence.

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | (none) | Needed to formulate your own prompts. Stays on the server. |
| `ANTHROPIC_MODEL` | `claude-opus-5-5` | Model for formulations and explanations. |
| `ANTHROPIC_EFFORT` | `high` | Reasoning effort for formulations (`low` to `max`). |
| `ANTHROPIC_EXPLAIN_EFFORT` | `low` | Reasoning effort for explanations. |
| `ANTHROPIC_TIMEOUT_S` | `180` | Longest wait between streamed chunks. |
| `ANTHROPIC_FALLBACKS` | `true` | If Claude declines a request, retry it server-side on the fallback model Anthropic recommends (beta). |
| `DEMO_MODE` | `false` | Never call Claude; only the example prompts work. For public demos. |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Browser origins allowed to call the API. |
| `DEFAULT_TIME_LIMIT_S`, `MAX_TIME_LIMIT_S` | `10`, `30` | Solver time limits in seconds. |
| `MAX_VARIABLES`, `MAX_CONSTRAINTS` | `5000`, `5000` | Largest model accepted, counted before it is built. |
| `MAX_REQUEST_BYTES`, `MAX_PROMPT_CHARS` | `512000`, `4000` | Request size limits. |
| `RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_PER_DAY` | `6`, `150` | Claude calls per client IP. Recorded answers don't count. |
| `RATE_LIMIT_GLOBAL_PER_MINUTE` | `30` | Claude calls across all clients. |
| `TRUST_PROXY_HEADERS` | `false` | Behind one reverse proxy, rate-limit by the address it appends to `X-Forwarded-For`. |
| `SOLVER_THREADS` | `4` | HiGHS threads (one pool per process). |
| `LOG_LEVEL` | `INFO` | Python log level. |

Frontend: set `VITE_API_BASE` only when the API is served from another origin. In development, Vite proxies `/api` to `OPTIMUM_BACKEND_URL` (default `http://127.0.0.1:8000`).

## Tests and benchmarks

```bash
make check   # ruff, ruff format, mypy --strict; eslint, prettier, tsc
make test    # pytest and vitest; no API calls
make bench   # solve the 15 benchmark models and compare with their known optima
```

The backend tests (378) cover:
- the expression parser, the validator and the unit check;
- the compiler, both solver back ends, sensitivity, and the infeasibility and unbounded diagnosis;
- explanation grounding, rate limits and the API.

They also run every exported script in its own interpreter (Pyomo, OR-Tools, and CP-SAT where it applies). The frontend tests (151) render real API payloads, exported from the backend with `make fixtures`, so the TypeScript types are checked against what the server returns.

### The benchmark suite

| Problem | Class | Size | Known optimum | Where the optimum comes from |
|---|---|---|---|---|
| Product mix | IP | 2 × 2 | \$3,600 | Worked by hand: both limits bind at x = 60, y = 40, the best corner of the feasible region. |
| Missing number | IP | 2 × 2 | \$3,600 | The product mix with the labor limit left out: a correct model asks for it. |
| Toy workshop | LP | 2 × 3 | \$180 | Winston, *Operations Research: Applications and Algorithms*, ch. 3 (the Giapetto LP). |
| Diet | LP | 6 × 9 | 92.5 cents | Adapted from Polly's diet problem in Chvátal, *Linear Programming* (1983); HiGHS and GLOP agree. |
| Transportation | LP | 6 × 5 | \$153,675 | GAMS Model Library `trnsport` (Dantzig, 1963). |
| Assignment | BIP | 16 × 8 | 13 days | All 24 assignments enumerated; 13 is the unique minimum. |
| Knapsack | BIP | 8 × 1 | \$292 | All 256 loads enumerated; loading by fee per kg earns only \$280. |
| Feed blending | LP | 4 × 5 | \$288.80 | Hand-built; HiGHS and GLOP agree, with protein, fiber and the calcium ceiling binding. |
| Production planning | LP | 12 × 12 | \$366,750 | Hand-built; HiGHS and GLOP agree: build ahead in January and February, 50 overtime bikes in March. |
| Shift scheduling | IP | 7 × 7 | 23 employees | Winston's post-office problem: the LP relaxation needs 22⅓, so no schedule uses fewer than 23. |
| Facility location | MILP | 24 × 9 | \$432,000 | Hand-built; the shipping LP solved for every feasible set of centers. |
| Capital budgeting | BIP | 6 × 4 | \$260 thousand | All 64 project sets enumerated; the best leaves out the project with the highest NPV. |
| Portfolio allocation | LP | 5 × 8 | \$34,187.50 | Hand-built; HiGHS and GLOP agree, with the risk limit and one fund cap binding. |
| Infeasible contracts | IP | 2 × 3 | infeasible | The contracts alone need 185 carpentry hours; 160 are available. |
| Unbounded bakery | IP | 2 × 2 | unbounded | Nothing limits production, so profit grows without bound. |

Size is variables × constraints. A model passes when the server's own solve reaches the known optimum (relative tolerance 10⁻⁶) with the right status. The missing-number problem also requires the model to ask for exactly the missing number rather than invent one. Grading never calls Claude. The tests also check the binary problems by enumerating every 0/1 plan.

**Claude on the same prompts.** On 14 December 2026, Claude Opus 5.5 (`claude-opus-5-5`, effort `high`) formulated each of the 15 prompts once. Every model it wrote reached the known optimum on the first attempt, without a repair turn. It asked for the missing labor hours instead of inventing them, and its models of the infeasible and unbounded problems are infeasible and unbounded, as they should be. A formulation took 8 to 19 seconds (median 12) and 875 to 2,525 output tokens (median 1,441). This is one run per prompt, not a measure of how often a run succeeds.

<details>
<summary>Per-problem results</summary>

| Problem | Result | Attempts | Time | Output tokens |
|---|---|---|---|---|
| Product mix | \$3,600, as known | 1 | 7.6 s | 875 |
| Missing number | asked for the labor hours; \$3,600 once given | 1 | 10.7 s | 899 |
| Toy workshop | \$180, as known | 1 | 17.7 s | 2,157 |
| Diet | 92.5 cents, as known | 1 | 17.5 s | 2,246 |
| Transportation | \$153,675, as known | 1 | 9.5 s | 1,254 |
| Assignment | 13 days, as known | 1 | 9.4 s | 1,179 |
| Knapsack | \$292, as known | 1 | 7.8 s | 936 |
| Feed blending | \$288.80, as known | 1 | 18.1 s | 2,429 |
| Production planning | \$366,750, as known | 1 | 14.1 s | 1,700 |
| Shift scheduling | 23 employees, as known | 1 | 18.6 s | 2,525 |
| Facility location | \$432,000, as known | 1 | 17.6 s | 2,287 |
| Capital budgeting | \$260 thousand, as known | 1 | 10.7 s | 1,441 |
| Portfolio allocation | \$34,187.50, as known | 1 | 11.7 s | 1,529 |
| Infeasible contracts | infeasible, as known | 1 | 10.0 s | 1,195 |
| Unbounded bakery | unbounded, as known | 1 | 12.1 s | 1,392 |

</details>

These answers are recorded in `backend/app/llm/recordings`, so the Studio's example prompts and the Benchmarks page replay them without a key. To run Claude yourself, `make bench-llm` (`optimum-bench llm`) sends each prompt to Claude, grades the model it writes with the same checks and prints a table; `--record` saves the answers that pass. `pytest -m llm` runs the product-mix and missing-number prompts as tests. Both spend API credits (the full run above used about 24,000 output tokens); the `LLM benchmarks` workflow runs it on GitHub when started by hand.

The **Benchmarks** page grades the reference models and the recorded answers as it opens. With a key, it can also run Claude live, one prompt at a time.

![The Benchmarks page: the 15 reference models and Claude's 15 recorded models all reach their known optimum](docs/benchmarks.png)

## Deployment

- `docker compose up --build` runs two containers. nginx on port 8080 serves the static build and proxies `/api`, including the streamed formulation, to uvicorn. Only port 8080 is published.
- To host the parts separately, deploy `backend/` as a Python web service with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Set `CORS_ORIGINS` to the frontend's origin, and `TRUST_PROXY_HEADERS=true` behind the platform's proxy. Build `frontend/` with `VITE_API_BASE` set to the API's URL and serve `dist/` from any static host.
- For a public demo, set `DEMO_MODE=true`: the example prompts replay recorded answers and no request can spend credits.
- Run one worker per container: the rate limits and the HiGHS thread pool are per process.

![An infeasible model: the conflicting constraints and the smallest fixes](docs/infeasible.png)

## Project layout

```
backend/app/
  ir/           schema, expression parser, validator, units, compiler, LaTeX, Pyomo builder
  solvers/      HiGHS (Pyomo) and OR-Tools (GLOP, CP-SAT) back ends, Auto selection
  analysis/     sensitivity, infeasible and unbounded diagnosis, 2-D geometry, sliders
  llm/          Claude client, formulation (prompt, repair, replay), grounded explanations
  export/       standalone Pyomo and OR-Tools script generators
  benchmarks/   the 15 problems, grading, the optimum-bench CLI
  api/          FastAPI routes, rate limits, request size limit
  pipeline.py   validate → compile → solve → analyse
frontend/src/
  api/          typed client and response types
  features/     studio, plot, analysis, benchmarks
  components/   small UI kit
  lib/          formatting, text matching, geometry helpers
```

## Future work

- Quadratic objectives (portfolio variance) and piecewise-linear costs, through the same IR.
- Edits as IR patches: ask Claude to change one constraint instead of formulating again.
- Warm-started re-solves and a job queue for larger models.
- A shared rate limiter (for example Redis) for deployments with several workers.
- Shareable links that capture a model and its slider settings.
- Scenarios: save slider settings and compare the plans side by side.

## License

MIT. See [LICENSE](LICENSE).
