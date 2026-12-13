import axios from 'axios'
import { getAuthToken, getCsrfToken, notifyUnauthorized } from '../features/auth/authToken'

// API configuration
export const API_CONFIG = {
  // Use relative URLs when behind nginx proxy, fallback to env vars for direct access
  BASE_URL: import.meta.env.VITE_API_HTTP_URL || '',  // Empty string means same origin
  WS_URL: import.meta.env.VITE_API_WS_URL || `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}`,
  
  // API endpoints
  ENDPOINTS: {
    AUTH: {
      LOGIN: '/api/auth/login',
      REGISTER: '/api/auth/register',
      LOGOUT: '/api/auth/logout',
      ME: '/api/auth/me',
    },
    CHAT: {
      SEND: '/api/chat',
      STATUS: '/api/chat/status',
    },
    CHATS: {
      CREATE: '/api/chats',
      LIST: '/api/chats',
      GET: '/api/chats/:id',
      UPDATE: '/api/chats/:id',
      DELETE: '/api/chats/:id',
    },
    MISSIONS: {
      CREATE: '/api/missions',
      STATUS: (id: string) => `/api/missions/${id}/status`,
      STATS: (id: string) => `/api/missions/${id}/stats`,
      PLAN: (id: string) => `/api/missions/${id}/plan`,
      REPORT: (id: string) => `/api/missions/${id}/report`,
      START: (id: string) => `/api/missions/${id}/start`,
      LOGS: (id: string) => `/api/missions/${id}/logs`,
      NOTES: (id: string) => `/api/missions/${id}/notes`,
      DRAFT: (id: string) => `/api/missions/${id}/draft`,
    },
    DOCUMENTS: {
      GROUPS: '/api/document-groups/',
      UPLOAD: '/api/documents/upload',
    },
    SYSTEM: {
      STATUS: '/api/system/status',
    },
    SETTINGS: {
      GET: '/api/me/settings',
      UPDATE: '/api/me/settings',
      TEST_CONNECTION: '/api/me/settings/test-connection',
      GET_MODELS: '/api/me/settings/models',
    },
    PROFILE: {
      GET: '/api/me/profile',
      UPDATE: '/api/me/profile',
    },
  },
}

// Token handling lives in one place: the access token is in memory only (the HttpOnly cookie
// authenticates after a reload) and the CSRF token comes from the login response or cookie.
export { getAuthToken } from '../features/auth/authToken'

// Create axios instance with automatic token handling
export const apiClient = axios.create({
  baseURL: API_CONFIG.BASE_URL,
  withCredentials: true, // Include cookies in requests
  headers: {
    'Content-Type': 'application/json',
  },
})

// Request interceptor to add Authorization and CSRF headers
apiClient.interceptors.request.use(
  (config) => {
    // Add Authorization header when a token is held in memory; otherwise the HttpOnly cookie authenticates
    const token = getAuthToken()
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }

    // Add CSRF token for state-changing methods
    if (config.method && ['post', 'put', 'delete', 'patch'].includes(config.method.toLowerCase())) {
      const csrfToken = getCsrfToken()
      if (csrfToken) {
        config.headers['x-csrf-token'] = csrfToken
        // console.log(`Adding CSRF token to ${config.method.toUpperCase()} ${config.url}:`, csrfToken.substring(0, 10) + '...')
      } else {
        console.warn(`CSRF token not found for ${config.method.toUpperCase()} ${config.url}`)
        console.warn('Available cookies:', document.cookie)
      }
    }

    return config
  },
  (error) => {
    return Promise.reject(error)
  }
)

// Response interceptor to handle authentication errors
apiClient.interceptors.response.use(
  (response) => {
    return response
  },
  (error) => {
    if (error.response?.status === 401) {
      // Only redirect to login for actual authentication failures (our own API)
      // Don't redirect for 401s from settings endpoints (model fetching, connection tests)
      // as these are external provider API errors, not Maestro auth errors
      const url = error.config?.url || ''
      const isSettingsEndpoint = url.includes('/me/settings/models') ||
                                  url.includes('/me/settings/test-connection')

      // Also check if the 401 is from an external API (non-relative URL or has external host)
      const isExternalApi = url.startsWith('http://') || url.startsWith('https://')

      if (!isSettingsEndpoint && !isExternalApi) {
        console.log('Authentication error detected, logging out')
        // Clear the auth store (registered by features/auth/store.ts)
        try {
          notifyUnauthorized()
        } catch (e) {
          // Ignore errors from the logout handler
        }

        // Redirect to login if not already there
        if (!window.location.pathname.includes('/login')) {
          window.location.href = '/login'
        }
      } else {
        console.log('401 error from settings/external endpoint - not logging out user')
      }
    }
    return Promise.reject(error)
  }
)

// Helper function to build full API URLs
export const buildApiUrl = (endpoint: string): string => {
  return `${API_CONFIG.BASE_URL}${endpoint}`
}


// Export default axios instance for backward compatibility
export default apiClient
