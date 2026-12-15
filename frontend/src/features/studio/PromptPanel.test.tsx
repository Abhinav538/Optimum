import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { PRODUCT_MIX_EXAMPLE, PRODUCT_MIX_RESULT, appConfig, clone } from '../../test/fixtures'
import { PromptPanel } from './PromptPanel'
import { useStudio } from './store'

beforeEach(() => {
  useStudio.setState(useStudio.getInitialState(), true)
})

describe('PromptPanel', () => {
  it('submits with Cmd/Ctrl+Enter', () => {
    const submit = vi.fn(async () => {})
    useStudio.setState({ prompt: 'Maximize something', submit })
    render(<PromptPanel />)
    const box = screen.getByRole('textbox', { name: /describe your optimization problem/i })
    fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true })
    expect(submit).toHaveBeenCalledTimes(1)
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(submit).toHaveBeenCalledTimes(1) // plain Enter inserts a newline
  })

  it('greys out solvers that cannot take the model on screen', () => {
    useStudio.setState({
      config: appConfig({
        solvers: [
          {
            id: 'highs',
            name: 'HiGHS',
            available: true,
            handles: ['LP', 'MILP', 'IP', 'BIP'],
            description: '',
          },
          { id: 'glop', name: 'GLOP', available: true, handles: ['LP'], description: '' },
          { id: 'cpsat', name: 'CP-SAT', available: true, handles: ['IP', 'BIP'], description: '' },
        ],
      }),
      result: clone(PRODUCT_MIX_RESULT), // every variable is integer
    })
    render(<PromptPanel />)
    expect(screen.getByRole('option', { name: 'GLOP (OR-Tools): LP only' })).toBeDisabled()
    expect(screen.getByRole('option', { name: 'CP-SAT (OR-Tools)' })).toBeEnabled()
    expect(screen.getByRole('option', { name: 'HiGHS' })).toBeEnabled()
  })

  it("highlights the hovered constraint's source phrase in the prompt", () => {
    useStudio.setState({
      prompt: PRODUCT_MIX_EXAMPLE.prompt,
      baseIr: PRODUCT_MIX_EXAMPLE.ir,
      result: clone(PRODUCT_MIX_RESULT),
      hover: { constraintId: 'labor', tunableId: null },
    })
    const { container } = render(<PromptPanel />)
    const marks = container.querySelectorAll('mark')
    expect(marks).toHaveLength(1)
    expect(marks[0]).toHaveTextContent('have 160 labor hours')
  })

  it('lists example chips and disables submit for an empty prompt', () => {
    useStudio.setState({
      examples: [
        {
          id: 'product_mix',
          title: 'Product mix',
          category: 'LP',
          tags: [],
          prompt: 'x',
          recorded: false,
        },
      ],
    })
    render(<PromptPanel />)
    expect(screen.getByRole('button', { name: 'Product mix' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /formulate & solve/i })).toBeDisabled()
  })

  it('features a few examples and links to the rest', () => {
    const example = (id: string, title: string) => ({
      id,
      title,
      category: 'LP',
      tags: [],
      prompt: `${title} prompt`,
      recorded: false,
    })
    useStudio.setState({
      examples: [
        example('product_mix', 'Product mix'),
        example('diet', 'Diet'),
        example('knapsack', 'Knapsack'),
        example('infeasible_production', 'Infeasible contracts'),
      ],
      sourceText: 'Knapsack prompt', // opened from the Benchmarks page
      source: {
        kind: 'gold',
        model: null,
        attempts: 0,
        elapsed_ms: null,
        recorded_at: null,
        usage: {},
        example_id: 'knapsack',
      },
    })
    render(<PromptPanel />)

    expect(screen.getByRole('button', { name: 'Product mix' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Infeasible contracts' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Knapsack' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('button', { name: 'Diet' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '1 more' })).toHaveAttribute('href', '#/benchmarks')
  })

  it('offers Cancel (and Esc) while formulating', () => {
    const cancelFormulation = vi.fn()
    useStudio.setState({ prompt: 'Minimize cost', phase: 'formulating', cancelFormulation })
    render(<PromptPanel />)
    expect(screen.getByRole('button', { name: /formulating/i })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    fireEvent.keyDown(screen.getByRole('textbox', { name: /describe/i }), { key: 'Escape' })
    expect(cancelFormulation).toHaveBeenCalledTimes(2)
  })

  it('lights the chip of the example behind the model on screen', () => {
    const example = { ...PRODUCT_MIX_EXAMPLE, recorded: true }
    useStudio.setState({
      examples: [example],
      prompt: example.prompt,
      sourceText: `${example.prompt.toUpperCase()}  `, // matched like the server does
      source: {
        kind: 'recorded',
        model: 'claude-opus-5-5',
        attempts: 1,
        elapsed_ms: 1000,
        recorded_at: null,
        usage: {},
        example_id: example.id,
      },
    })
    render(<PromptPanel />)
    expect(screen.getByRole('button', { name: example.title })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('warns before sending a custom prompt to a backend without an API key', () => {
    useStudio.setState({
      config: appConfig({ llm_available: false }),
      examples: [PRODUCT_MIX_EXAMPLE],
      prompt: 'Minimize the cost of my own problem',
    })
    const { rerender } = render(<PromptPanel />)
    expect(screen.getByText(/only the example prompts/i)).toBeInTheDocument()

    useStudio.setState({ prompt: PRODUCT_MIX_EXAMPLE.prompt })
    rerender(<PromptPanel />)
    expect(screen.queryByText(/only the example prompts/i)).not.toBeInTheDocument()

    useStudio.setState({ config: appConfig({ llm_available: true }), prompt: 'Anything' })
    rerender(<PromptPanel />)
    expect(screen.queryByText(/only the example prompts/i)).not.toBeInTheDocument()
  })
})
