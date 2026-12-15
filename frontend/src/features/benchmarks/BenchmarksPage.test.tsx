import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../../api/client'
import type {
  BenchmarkSummary,
  CheckRequest,
  CheckResponse,
  FormulateEvent,
  FormulateResultEvent,
} from '../../api/types'
import { PRODUCT_MIX_FORMULATE, appConfig, clone } from '../../test/fixtures'
import { useStudio } from '../studio/store'
import { BenchmarksPage } from './BenchmarksPage'

const RECORDING = {
  model: 'claude-opus-5-5',
  recorded_at: '2026-12-10T18:30:00Z',
  attempts: 1,
  elapsed_ms: 21_400,
  output_tokens: 3120,
}

function summary(
  id: string,
  title: string,
  extra: Partial<BenchmarkSummary> = {},
): BenchmarkSummary {
  return {
    id,
    title,
    category: 'Production',
    tags: [],
    prompt: `${title}: maximize profit.`,
    expected: {
      status: 'optimal',
      objective: 3600,
      objective_name: 'Profit',
      objective_unit: '$',
      sense: 'maximize',
      reference: `Worked by hand for ${title}.`,
      needs_input: [],
    },
    size: { problem_class: 'IP', variables: 2, constraints: 2 },
    recording: null,
    ...extra,
  }
}

function checked(id: string, req: CheckRequest, ok = true): CheckResponse {
  return {
    id,
    source: req.source,
    ok,
    detail: ok ? 'matches the known optimum' : 'objective 4200, expected 3600',
    status: 'optimal',
    objective: ok ? 3600 : 4200,
    solver: 'HiGHS 1.16.1 (via Pyomo)',
    solve_time_ms: 4.2,
    recording: req.source === 'recorded' ? RECORDING : null,
  }
}

/** The model at the end of the recorded /api/formulate stream for the reference prompt. */
const STREAMED = PRODUCT_MIX_FORMULATE.at(-1) as FormulateResultEvent

/** The AI's answer as /api/formulate streams it live: progress, then the model. */
function liveEvents(): FormulateEvent[] {
  return [
    ...PRODUCT_MIX_FORMULATE.slice(0, 2),
    {
      ...clone(STREAMED),
      source: {
        kind: 'live',
        model: 'claude-opus-5-5',
        attempts: 2,
        elapsed_ms: 18_000,
        recorded_at: null,
        usage: { output_tokens: 2500 },
        example_id: null,
      },
    },
  ]
}

function row(title: string): HTMLElement {
  const header = screen.getByRole('rowheader', { name: new RegExp(title) })
  return header.closest('tr') as HTMLElement
}

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
  useStudio.setState({ config: appConfig() })
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('BenchmarksPage', () => {
  it('grades every reference model as it opens', async () => {
    vi.spyOn(api, 'benchmarks').mockResolvedValue([
      summary('product_mix', 'Product mix'),
      summary('diet', 'Diet', {
        expected: { ...summary('diet', 'Diet').expected, objective: 92.5, objective_unit: 'cents' },
        size: { problem_class: 'LP', variables: 6, constraints: 9 },
      }),
    ])
    const check = vi
      .spyOn(api, 'checkBenchmark')
      .mockImplementation((id, req) => Promise.resolve(checked(id, req, id === 'product_mix')))
    render(<BenchmarksPage />)

    expect(await screen.findByText('Product mix')).toBeInTheDocument()
    await waitFor(() => expect(within(row('Product mix')).getByText('Pass')).toBeInTheDocument())
    expect(within(row('Diet')).getByText('Fail')).toBeInTheDocument()
    expect(within(row('Diet')).getByText('objective 4200, expected 3600')).toBeInTheDocument()
    expect(within(row('Diet')).getByText('92.5 cents')).toBeInTheDocument()
    expect(within(row('Diet')).getByText('6 × 9')).toBeInTheDocument()
    expect(within(row('Product mix')).getByText('$3,600')).toBeInTheDocument()
    expect(within(row('Product mix')).getByText('Maximum profit')).toBeInTheDocument()

    const tile = screen.getByRole('region', { name: 'Reference models' })
    expect(tile).toHaveTextContent('1/ 2')
    expect(tile).toHaveTextContent('1 failed; the rest reach the known optimum')
    expect(check).toHaveBeenCalledTimes(2)
    expect(check).toHaveBeenCalledWith('product_mix', { source: 'reference' }, expect.anything())
    // Nothing is recorded and there is no API key: no AI column results, no live run.
    expect(screen.getByRole('region', { name: 'AI formulations' })).toHaveTextContent(
      'No recorded answers yet.',
    )
    expect(within(row('Diet')).getByText('Not recorded')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Run all/ })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Live run' })).toHaveTextContent(
      'Add ANTHROPIC_API_KEY to backend/.env',
    )
  })

  it("grades the AI's recorded answers and shows when they were recorded", async () => {
    vi.spyOn(api, 'benchmarks').mockResolvedValue([
      summary('product_mix', 'Product mix', { recording: RECORDING }),
      summary('diet', 'Diet'),
    ])
    const check = vi
      .spyOn(api, 'checkBenchmark')
      .mockImplementation((id, req) => Promise.resolve(checked(id, req)))
    render(<BenchmarksPage />)

    const tile = await screen.findByRole('region', { name: 'AI formulations · recorded' })
    await waitFor(() => expect(tile).toHaveTextContent('All reach the known optimum'))
    expect(tile).toHaveTextContent('1/ 1')
    expect(tile).toHaveTextContent('Recorded Dec 10, 2026')
    expect(check).toHaveBeenCalledWith('product_mix', { source: 'recorded' }, expect.anything())
    expect(check).not.toHaveBeenCalledWith('diet', { source: 'recorded' }, expect.anything())
    expect(within(row('Diet')).getByText('Not recorded')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^Product mix/ }))
    const details = document.getElementById('benchmark-product_mix-details') as HTMLElement
    expect(details).toHaveTextContent('Product mix: maximize profit.')
    expect(details).toHaveTextContent('Worked by hand for Product mix.')
    expect(details).toHaveTextContent('HiGHS 1.16.1 (via Pyomo), 4.2 ms')
    expect(details).toHaveTextContent('1 attempt · 21.40 s · 3,120 output tokens')
    expect(details).toHaveTextContent('Recorded Dec 10, 2026')
    // The recording's model id is not shown anywhere on the page.
    expect(document.body).not.toHaveTextContent(/claude/i)
    expect(screen.getByRole('button', { name: /^Product mix/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('formulates each prompt live, then grades the model it wrote', async () => {
    useStudio.setState({ config: appConfig({ llm_configured: true, llm_available: true }) })
    vi.spyOn(api, 'benchmarks').mockResolvedValue([
      summary('product_mix', 'Product mix'),
      summary('diet', 'Diet'),
    ])
    const check = vi
      .spyOn(api, 'checkBenchmark')
      .mockImplementation((id, req) => Promise.resolve(checked(id, req, id === 'product_mix')))
    const formulate = vi.spyOn(api, 'formulate').mockImplementation((_prompt, onEvent) => {
      liveEvents().forEach(onEvent)
      return Promise.resolve()
    })
    render(<BenchmarksPage />)

    const run = await screen.findByRole('button', { name: 'Run all' })
    expect(screen.getByRole('region', { name: 'Live run' })).toHaveTextContent(
      'Formulate every prompt live',
    )
    fireEvent.click(run)

    const tile = screen.getByRole('region', { name: 'AI formulations · live' })
    await waitFor(() => expect(tile).toHaveTextContent('1 failed'))
    expect(tile).toHaveTextContent('1/ 2')
    expect(formulate).toHaveBeenCalledTimes(2)
    expect(formulate).toHaveBeenCalledWith(
      'Product mix: maximize profit.',
      expect.any(Function),
      expect.objectContaining({ useRecordings: false }),
    )
    expect(check).toHaveBeenCalledWith(
      'product_mix',
      { source: 'model', ir: STREAMED.ir },
      expect.anything(),
    )
    expect(screen.getByRole('button', { name: 'Run again' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^Diet/ }))
    const details = document.getElementById('benchmark-diet-details') as HTMLElement
    expect(details).toHaveTextContent('Fail: objective 4200, expected 3600')
    expect(details).toHaveTextContent('2 attempts · 18.00 s · 2,500 output tokens')
    expect(details).not.toHaveTextContent('Recorded')
    expect(document.body).not.toHaveTextContent(/claude/i)
  })

  it('waits out a rate limit and tries again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    useStudio.setState({ config: appConfig({ llm_configured: true, llm_available: true }) })
    vi.spyOn(api, 'benchmarks').mockResolvedValue([summary('product_mix', 'Product mix')])
    vi.spyOn(api, 'checkBenchmark').mockImplementation((id, req) =>
      Promise.resolve(checked(id, req)),
    )
    const formulate = vi
      .spyOn(api, 'formulate')
      .mockRejectedValueOnce(new ApiError('http', 'Too many requests.', 429, null, 12))
      .mockImplementation((_prompt, onEvent) => {
        liveEvents().forEach(onEvent)
        return Promise.resolve()
      })
    render(<BenchmarksPage />)

    fireEvent.click(await screen.findByRole('button', { name: 'Run all' }))
    expect(await screen.findByText('Rate limited: retrying in 12 s…')).toBeInTheDocument()
    expect(formulate).toHaveBeenCalledTimes(1)

    await act(() => vi.advanceTimersByTimeAsync(12_000))
    await waitFor(() =>
      expect(screen.getByRole('region', { name: 'AI formulations · live' })).toHaveTextContent(
        'All reach the known optimum',
      ),
    )
    expect(formulate).toHaveBeenCalledTimes(2)
  })

  it('reports a model the backend did not formulate live', async () => {
    useStudio.setState({ config: appConfig({ llm_configured: true, llm_available: true }) })
    vi.spyOn(api, 'benchmarks').mockResolvedValue([summary('product_mix', 'Product mix')])
    const check = vi
      .spyOn(api, 'checkBenchmark')
      .mockImplementation((id, req) => Promise.resolve(checked(id, req)))
    vi.spyOn(api, 'formulate').mockImplementation((_prompt, onEvent) => {
      PRODUCT_MIX_FORMULATE.forEach(onEvent) // a recorded answer, replayed: no live call
      return Promise.resolve()
    })
    render(<BenchmarksPage />)

    fireEvent.click(await screen.findByRole('button', { name: 'Run all' }))
    expect(
      await screen.findByText('The backend did not formulate it live (no API key?).'),
    ).toBeInTheDocument()
    expect(check).not.toHaveBeenCalledWith(
      'product_mix',
      expect.objectContaining({ source: 'model' }),
      expect.anything(),
    )
  })

  it('cancels a live run and leaves the rest unrun', async () => {
    useStudio.setState({ config: appConfig({ llm_configured: true, llm_available: true }) })
    vi.spyOn(api, 'benchmarks').mockResolvedValue([
      summary('product_mix', 'Product mix'),
      summary('diet', 'Diet'),
    ])
    vi.spyOn(api, 'checkBenchmark').mockImplementation((id, req) =>
      Promise.resolve(checked(id, req)),
    )
    const formulate = vi.spyOn(api, 'formulate').mockImplementation(
      (_prompt, onEvent, opts) =>
        new Promise((_resolve, reject) => {
          onEvent({ type: 'status', step: 'read', label: 'Reading the problem' })
          opts?.signal?.addEventListener('abort', () =>
            reject(new ApiError('aborted', 'Request cancelled.')),
          )
        }),
    )
    render(<BenchmarksPage />)

    fireEvent.click(await screen.findByRole('button', { name: 'Run all' }))
    expect(await screen.findByText('Reading the problem')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Live run progress' })).toHaveAttribute(
      'aria-valuenow',
      '0',
    )
    expect(screen.getByText('Formulating 1 of 2…')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(await screen.findByRole('button', { name: 'Run again' })).toBeInTheDocument()
    expect(formulate).toHaveBeenCalledTimes(1)
    expect(within(row('Product mix')).getByText('Not run')).toBeInTheDocument()
    expect(within(row('Diet')).getByText('Not run')).toBeInTheDocument()
  })

  it('offers a retry when the list fails to load', async () => {
    const list = vi
      .spyOn(api, 'benchmarks')
      .mockRejectedValueOnce(new ApiError('network', "Can't reach the Optimum backend."))
      .mockResolvedValue([summary('product_mix', 'Product mix')])
    vi.spyOn(api, 'checkBenchmark').mockImplementation((id, req) =>
      Promise.resolve(checked(id, req)),
    )
    render(<BenchmarksPage />)

    expect(await screen.findByText('Could not load the benchmarks')).toBeInTheDocument()
    expect(screen.getByText("Can't reach the Optimum backend.")).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Product mix')).toBeInTheDocument()
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('opens a benchmark in the Studio', async () => {
    const openBenchmark = vi.fn().mockResolvedValue(undefined)
    useStudio.setState({ openBenchmark })
    vi.spyOn(api, 'benchmarks').mockResolvedValue([summary('diet', 'Diet')])
    vi.spyOn(api, 'checkBenchmark').mockImplementation((id, req) =>
      Promise.resolve(checked(id, req)),
    )
    window.location.hash = '#/benchmarks'
    render(<BenchmarksPage />)

    fireEvent.click(await screen.findByRole('button', { name: 'Open Diet in the Studio' }))
    expect(openBenchmark).toHaveBeenCalledWith('diet')
    expect(window.location.hash).toBe('#/')
  })
})
