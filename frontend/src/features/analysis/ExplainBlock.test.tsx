import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../../api/client'
import type { Explanation, ExplanationsMode, ModelResult } from '../../api/types'
import { INFEASIBLE_RESULT, PRODUCT_MIX_RESULT, appConfig, clone } from '../../test/fixtures'
import { useStudio } from '../studio/store'
import { ExplainBlock } from './ExplainBlock'

const EXPLANATION: Explanation = {
  topic: 'solution',
  text: 'Make 60 units of Product A and 40 of Product B for a profit of $3,600.',
  source: 'live',
  model: 'claude-opus-5-5',
  attempts: 1,
  elapsed_ms: 2400,
  recorded_at: null,
  note: null,
  facts_hash: '53e780b57a747aa8',
}

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
})

afterEach(() => {
  vi.restoreAllMocks()
})

function show(
  result: ModelResult = clone(PRODUCT_MIX_RESULT),
  mode: ExplanationsMode = 'live',
  overrides: Record<string, number> = {},
) {
  useStudio.setState({
    config: appConfig({ explanations: mode }),
    result,
    baseIr: result.ir,
    overrides,
    solver: 'auto',
    phase: 'ready',
  })
  return render(<ExplainBlock />)
}

const explainButton = () => screen.queryByRole('button', { name: /Explain this result/ })

describe('ExplainBlock', () => {
  it('is hidden when this server cannot explain results', () => {
    show(clone(PRODUCT_MIX_RESULT), 'off')
    expect(explainButton()).not.toBeInTheDocument()
  })

  it('is not offered for a result with nothing to explain', () => {
    const result = clone(PRODUCT_MIX_RESULT)
    Object.assign(result.solution!, { status: 'time_limit', objective: null })
    show(result)
    expect(explainButton()).not.toBeInTheDocument()
  })

  it('is offered for an infeasible model', () => {
    show(clone(INFEASIBLE_RESULT))
    expect(explainButton()).toBeInTheDocument()
  })

  it('sends the model on screen and shows the grounded answer', async () => {
    const spy = vi.spyOn(api, 'explain').mockResolvedValue(EXPLANATION)
    show(clone(PRODUCT_MIX_RESULT), 'live', { 'param:labor_hours': 170 })
    fireEvent.click(explainButton()!)
    expect(await screen.findByText(EXPLANATION.text)).toBeInTheDocument()
    expect(screen.getByText(/^AI explanation · every number checked/)).toBeInTheDocument()
    expect(spy.mock.calls[0][0]).toEqual({
      ir: PRODUCT_MIX_RESULT.ir,
      overrides: { 'param:labor_hours': 170 },
      solver: 'auto',
    })
  })

  it('labels a recorded explanation', async () => {
    vi.spyOn(api, 'explain').mockResolvedValue({
      ...EXPLANATION,
      source: 'recorded',
      recorded_at: '2026-12-11T00:00:00+00:00',
    })
    show(clone(PRODUCT_MIX_RESULT), 'recorded')
    fireEvent.click(explainButton()!)
    const caption = await screen.findByText(/^Recorded AI explanation/)
    // The tooltip gives the recording date, not the model id the server reports.
    expect(caption.closest('figcaption')).toHaveAttribute('title', 'recorded 2026-12-11')
  })

  it('says so when the solver summary replaced an ungrounded answer', async () => {
    const note =
      "The AI's explanation cited numbers the solver did not report (3,700), so the solver's own summary is shown instead."
    vi.spyOn(api, 'explain').mockResolvedValue({
      ...EXPLANATION,
      source: 'solver',
      model: null,
      text: 'The best plan gives a profit of $3,600.',
      note,
    })
    show()
    fireEvent.click(explainButton()!)
    expect(await screen.findByText(note)).toBeInTheDocument()
  })

  it('explains why there is no explanation, without a pointless retry', async () => {
    const detail = 'This demo only replays recorded explanations, and none matches this result.'
    vi.spyOn(api, 'explain').mockRejectedValue(new ApiError('http', detail, 503))
    show(clone(PRODUCT_MIX_RESULT), 'recorded')
    fireEvent.click(explainButton()!)
    expect(await screen.findByRole('status')).toHaveTextContent(detail)
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })

  it('offers a retry after an upstream failure', async () => {
    const spy = vi
      .spyOn(api, 'explain')
      .mockRejectedValueOnce(new ApiError('http', 'The AI service is temporarily overloaded.', 502))
      .mockResolvedValueOnce(EXPLANATION)
    show()
    fireEvent.click(explainButton()!)
    expect(await screen.findByRole('alert')).toHaveTextContent('overloaded')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(EXPLANATION.text)).toBeInTheDocument()
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('drops the explanation when the result changes', async () => {
    vi.spyOn(api, 'explain').mockResolvedValue(EXPLANATION)
    show()
    fireEvent.click(explainButton()!)
    await screen.findByText(EXPLANATION.text)
    act(() => useStudio.setState({ result: clone(PRODUCT_MIX_RESULT) })) // e.g. a slider moved
    expect(screen.queryByText(EXPLANATION.text)).not.toBeInTheDocument()
    expect(explainButton()).toBeInTheDocument()
  })

  it('cancels a request whose result was replaced', () => {
    let signal: AbortSignal | undefined
    vi.spyOn(api, 'explain').mockImplementation((_req, s) => {
      signal = s
      return new Promise<Explanation>(() => {})
    })
    show()
    fireEvent.click(explainButton()!)
    expect(screen.getByLabelText('Explaining the result')).toBeInTheDocument()
    act(() => useStudio.setState({ result: clone(PRODUCT_MIX_RESULT) }))
    expect(signal?.aborted).toBe(true)
  })
})
