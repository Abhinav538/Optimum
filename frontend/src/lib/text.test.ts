import { describe, expect, it } from 'vitest'

import { findPhrase, segmentText } from './text'

const PROMPT =
  'Maximize factory profit when Product A earns $40 and Product B earns $30 per unit. ' +
  'Product A requires two labor hours and Product B requires one. We can make at most 100 ' +
  'units total and have 160 labor hours.'

describe('findPhrase', () => {
  it('finds an exact phrase', () => {
    const span = findPhrase(PROMPT, 'have 160 labor hours')
    expect(span).not.toBeNull()
    expect(PROMPT.slice(span!.start, span!.end)).toBe('have 160 labor hours')
  })

  it('ignores case, extra whitespace, curly quotes and trailing punctuation', () => {
    const text = 'We can  make\nat most 100 units “total”.'
    const span = findPhrase(text, 'we can make at most 100 units "total".')
    expect(text.slice(span!.start, span!.end)).toBe('We can  make\nat most 100 units “total”.')
    const loose = findPhrase(PROMPT, 'We can make at most 100 units total.')
    expect(PROMPT.slice(loose!.start, loose!.end)).toBe('We can make at most 100 units total')
  })

  it('returns null when the phrase is absent or empty', () => {
    expect(findPhrase(PROMPT, 'overtime costs $12')).toBeNull()
    expect(findPhrase(PROMPT, '')).toBeNull()
    expect(findPhrase(PROMPT, null)).toBeNull()
  })
})

describe('segmentText', () => {
  it('splits text around highlighted spans', () => {
    expect(segmentText('abcdef', [{ start: 1, end: 3, tone: 'hot' }])).toEqual([
      { text: 'a', tone: null },
      { text: 'bc', tone: 'hot' },
      { text: 'def', tone: null },
    ])
  })

  it('clips overlapping spans', () => {
    const parts = segmentText('abcdef', [
      { start: 0, end: 4, tone: 'a' },
      { start: 2, end: 6, tone: 'b' },
    ])
    expect(parts.map((p) => p.text).join('')).toBe('abcdef')
    expect(parts).toEqual([
      { text: 'abcd', tone: 'a' },
      { text: 'ef', tone: 'b' },
    ])
  })
})
