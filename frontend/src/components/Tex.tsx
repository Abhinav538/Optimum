import katex from 'katex'
import { memo, useMemo } from 'react'

import { cn } from '../lib/cn'

interface TexProps {
  math: string
  display?: boolean
  className?: string
}

/**
 * KaTeX output for LaTeX produced by the backend renderer. `trust: false` (the default) keeps
 * \href, \url and friends disabled, and errors render inline instead of throwing.
 */
export const Tex = memo(function Tex({ math, display = false, className }: TexProps) {
  const html = useMemo(
    () =>
      katex.renderToString(math, {
        displayMode: display,
        throwOnError: false,
        strict: 'ignore',
        output: 'html',
        maxSize: 20,
        maxExpand: 500,
      }),
    [math, display],
  )
  return <span className={cn('tex', className)} dangerouslySetInnerHTML={{ __html: html }} />
})
