/**
 * Last-resort logging for errors nothing else caught (unhandled promise rejections
 * and uncaught script errors), with a de-duplicated toast so failures are not silent.
 */
import { emitToast } from './toastBus'

const TOAST_COOLDOWN_MS = 5000

export const installGlobalErrorHandlers = () => {
  let lastToastAt = 0

  const report = (title: string, error: unknown) => {
    console.error(title, error)
    const now = Date.now()
    if (now - lastToastAt < TOAST_COOLDOWN_MS) return
    lastToastAt = now
    emitToast({
      type: 'error',
      title: 'Something went wrong',
      message: 'An unexpected error occurred. Check the console for details.',
    })
  }

  window.addEventListener('unhandledrejection', (event) => {
    report('Unhandled promise rejection:', event.reason)
  })

  window.addEventListener('error', (event) => {
    // Ignore resource load errors (e.g. a missing image); they bubble here without an Error
    if (!event.error && !event.message) return
    // The benign ResizeObserver notification is not an application error
    if (event.message?.includes('ResizeObserver loop')) return
    report('Uncaught error:', event.error ?? event.message)
  })
}
