export const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

/** Label for the primary modifier key in shortcut hints. */
export const MOD_KEY = isMac ? '⌘' : 'Ctrl'

/** Hash-based navigation (the app has two pages; no router dependency needed). */
export function navigate(hash: string): void {
  window.location.hash = hash
}
