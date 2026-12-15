/**
 * Locate a phrase the model quoted from the prompt (a constraint's `source_text`) inside the
 * prompt the user sees, tolerating case, whitespace, quote-style and dash differences.
 */

export interface Span {
  start: number
  end: number
}

const FOLD: Record<string, string> = {
  '‘': "'",
  '’': "'",
  '“': '"',
  '”': '"',
  '–': '-',
  '—': '-',
  '−': '-',
  ' ': ' ',
}

/** Normalised text plus, for every normalised character, its index in the original. */
function normalize(text: string): { norm: string; map: number[] } {
  let norm = ''
  const map: number[] = []
  let lastWasSpace = true // also trims leading whitespace
  for (let i = 0; i < text.length; i++) {
    let ch = FOLD[text[i]] ?? text[i]
    if (/\s/.test(ch)) {
      if (lastWasSpace) continue
      ch = ' '
      lastWasSpace = true
    } else {
      lastWasSpace = false
    }
    norm += ch.toLowerCase()
    map.push(i)
  }
  if (norm.endsWith(' ')) {
    norm = norm.slice(0, -1)
    map.pop()
  }
  return { norm, map }
}

export function findPhrase(haystack: string, needle: string | null | undefined): Span | null {
  if (!needle) return null
  const h = normalize(haystack)
  const candidates = [needle, needle.replace(/[\s.,;:!?]+$/u, '')]
  for (const candidate of candidates) {
    const n = normalize(candidate).norm
    if (n.length < 2) continue
    const at = h.norm.indexOf(n)
    if (at >= 0) return { start: h.map[at], end: h.map[at + n.length - 1] + 1 }
  }
  return null
}

/** Split text into plain and highlighted segments for rendering behind a textarea. */
export function segmentText(
  text: string,
  spans: readonly (Span & { tone: string })[],
): { text: string; tone: string | null }[] {
  const ordered = [...spans].filter((s) => s.end > s.start).sort((a, b) => a.start - b.start)
  const out: { text: string; tone: string | null }[] = []
  let pos = 0
  for (const s of ordered) {
    const start = Math.max(s.start, pos)
    if (start >= s.end) continue
    if (start > pos) out.push({ text: text.slice(pos, start), tone: null })
    out.push({ text: text.slice(start, s.end), tone: s.tone })
    pos = s.end
  }
  if (pos < text.length) out.push({ text: text.slice(pos), tone: null })
  return out
}

/** The backend's rule for matching a prompt to a recording: whitespace- and case-insensitive. */
export function normalizePrompt(text: string): string {
  return text.split(/\s+/).filter(Boolean).join(' ').toLowerCase()
}
