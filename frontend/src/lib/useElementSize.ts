import { useLayoutEffect, useState, type RefObject } from 'react'

/** Width/height of an element, kept current with a ResizeObserver. */
export function useElementSize(
  ref: RefObject<HTMLElement | null>,
  fallbackWidth = 640,
): { width: number; height: number } {
  const [size, setSize] = useState({ width: fallbackWidth, height: 0 })

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => {
      const rect = el.getBoundingClientRect()
      if (rect.width > 0) {
        setSize((prev) =>
          Math.abs(prev.width - rect.width) < 0.5 && Math.abs(prev.height - rect.height) < 0.5
            ? prev
            : { width: rect.width, height: rect.height },
        )
      }
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [ref])

  return size
}
