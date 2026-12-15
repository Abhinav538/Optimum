import { create } from 'zustand'

export interface Toast {
  id: number
  message: string
  tone: 'neutral' | 'good' | 'critical'
}

interface ToastState {
  toasts: Toast[]
  push(message: string, tone?: Toast['tone']): void
  dismiss(id: number): void
}

let nextId = 1

export const useToasts = create<ToastState>()((set, get) => ({
  toasts: [],
  push(message, tone = 'neutral') {
    const id = nextId++
    set({ toasts: [...get().toasts.slice(-2), { id, message, tone }] })
    setTimeout(() => get().dismiss(id), 2600)
  },
  dismiss(id) {
    set({ toasts: get().toasts.filter((t) => t.id !== id) })
  },
}))

export const toast = (message: string, tone?: Toast['tone']) =>
  useToasts.getState().push(message, tone)

export async function copyText(text: string, what: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    toast(`${what} copied to clipboard`, 'good')
  } catch {
    toast(`Couldn't copy ${what.toLowerCase()} (clipboard unavailable)`, 'critical')
  }
}
