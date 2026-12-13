/**
 * Single place that knows how requests are authenticated.
 *
 * The access token returned by /api/auth/login is kept in memory only (never in localStorage),
 * so an XSS bug cannot lift a long-lived token out of storage. After a page reload there is no
 * in-memory token: the HttpOnly `access_token` cookie set by the backend authenticates requests,
 * and state-changing requests must then carry the CSRF token (double-submit cookie) in the
 * X-CSRF-Token header. Requests that carry `Authorization: Bearer` are CSRF-exempt server-side.
 *
 * This module has no imports so that the axios client, the auth store and the WebSocket
 * services can all use it without import cycles.
 */

let accessToken: string | null = null
let csrfToken: string | null = null
let unauthorizedHandler: (() => void) | null = null

const UNSAFE_METHODS = ['post', 'put', 'patch', 'delete']

export const setAuthToken = (token: string | null): void => {
  accessToken = token
}

/** The in-memory access token, or null (then the HttpOnly cookie authenticates). */
export const getAuthToken = (): string | null => accessToken

const readCookie = (name: string): string | null => {
  if (typeof document === 'undefined') return null
  for (const cookie of document.cookie.split(';')) {
    const [key, ...rest] = cookie.trim().split('=')
    if (key === name) return decodeURIComponent(rest.join('='))
  }
  return null
}

export const setCsrfToken = (token: string | null): void => {
  csrfToken = token
}

/** CSRF token from the login response, falling back to the readable `csrf_token` cookie. */
export const getCsrfToken = (): string | null => csrfToken || readCookie('csrf_token')

export const isUnsafeMethod = (method?: string): boolean =>
  !!method && UNSAFE_METHODS.includes(method.toLowerCase())

/** Auth headers for raw fetch() calls (use with `credentials: 'include'`). */
export const authHeaders = (method: string = 'GET'): Record<string, string> => {
  const headers: Record<string, string> = {}
  const token = getAuthToken()
  if (token) headers['Authorization'] = `Bearer ${token}`
  if (isUnsafeMethod(method)) {
    const csrf = getCsrfToken()
    if (csrf) headers['X-CSRF-Token'] = csrf
  }
  return headers
}

/** Registered by the auth store; called by the API client on a 401 from our own API. */
export const setUnauthorizedHandler = (handler: (() => void) | null): void => {
  unauthorizedHandler = handler
}

export const notifyUnauthorized = (): void => {
  unauthorizedHandler?.()
}
