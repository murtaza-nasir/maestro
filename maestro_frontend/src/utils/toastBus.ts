/**
 * Lets non-React code (services, global error handlers) raise a toast.
 * ToastProvider listens for this event and renders it.
 */
export interface ToastEventDetail {
  type: 'success' | 'error' | 'warning' | 'info'
  title: string
  message: string
  duration?: number
}

export const TOAST_EVENT = 'maestro:toast'

export const emitToast = (toast: ToastEventDetail) => {
  if (typeof window === 'undefined') return
  window.dispatchEvent(new CustomEvent<ToastEventDetail>(TOAST_EVENT, { detail: toast }))
}
