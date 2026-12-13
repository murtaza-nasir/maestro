import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { apiClient } from '../../config/api'
import {
  setAuthToken,
  getAuthToken,
  setCsrfToken as setCsrfTokenValue,
  getCsrfToken as getCsrfTokenValue,
  setUnauthorizedHandler,
} from './authToken'

interface User {
  id: number
  username: string
  is_admin: boolean
  is_active: boolean
  role: string
  user_type: string
}

interface AuthState {
  user: User | null
  isAuthenticated: boolean
  csrfToken: string | null
  accessToken: string | null
  login: (username: string, password: string, rememberMe?: boolean) => Promise<void>
  register: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
  setCsrfToken: (token: string) => void
  setAccessToken: (token: string) => void
  getAccessToken: () => string | null
  getCsrfToken: () => string | null
  checkAuth: () => Promise<void>
}

// @ts-ignore - Zustand v4/v5 TypeScript compatibility issues
export const useAuthStore = create<AuthState>()(
  // @ts-ignore
  persist(
    (set) => ({
      user: null,
      isAuthenticated: false,
      csrfToken: null,
      accessToken: null,

      login: async (username: string, password: string, rememberMe?: boolean) => {
        try {
          const formData = new FormData()
          formData.append('username', username)
          formData.append('password', password)
          
          const headers: Record<string, string> = {
            'Content-Type': 'application/x-www-form-urlencoded',
          }
          
          if (rememberMe) {
            headers['X-Remember-Me'] = 'true'
          }

          const response = await apiClient.post('/api/auth/login', 
            new URLSearchParams(formData as any), 
            { headers }
          )
          
          if (response.data.access_token) {
            // Token stays in memory only; the HttpOnly cookie covers page reloads
            setAuthToken(response.data.access_token)
            setCsrfTokenValue(response.data.csrf_token || null)
            set({
              user: response.data.user,
              isAuthenticated: true,
              accessToken: response.data.access_token,
              csrfToken: response.data.csrf_token || null
            })

            apiClient.defaults.headers.common['Authorization'] = `Bearer ${response.data.access_token}`
          }
        } catch (error) {
          console.error('Login failed:', error)
          throw error
        }
      },

      register: async (username: string, password: string) => {
        try {
          const response = await apiClient.post('/api/auth/register', {
            username,
            password
          })
          
          if (response.data.access_token) {
            setAuthToken(response.data.access_token)
            set({
              user: response.data.user,
              isAuthenticated: true,
              accessToken: response.data.access_token
            })

            apiClient.defaults.headers.common['Authorization'] = `Bearer ${response.data.access_token}`
          }
        } catch (error) {
          console.error('Registration failed:', error)
          throw error
        }
      },

      logout: async () => {
        try {
          await apiClient.post('/api/auth/logout')
        } catch (error) {
          console.error('Logout request failed:', error)
        } finally {
          setAuthToken(null)
          setCsrfTokenValue(null)
          set({
            user: null,
            isAuthenticated: false,
            accessToken: null,
            csrfToken: null
          })

          delete apiClient.defaults.headers.common['Authorization']
        }
      },

      setCsrfToken: (token: string) => {
        setCsrfTokenValue(token)
        set({ csrfToken: token })
        apiClient.defaults.headers.common['X-CSRF-Token'] = token
      },

      setAccessToken: (token: string) => {
        setAuthToken(token)
        set({ accessToken: token })
        apiClient.defaults.headers.common['Authorization'] = `Bearer ${token}`
      },

      getAccessToken: () => {
        return getAuthToken()
      },

      getCsrfToken: () => {
        // Falls back to the csrf_token cookie after a page reload
        return getCsrfTokenValue()
      },

      checkAuth: async () => {
        try {
          // No token check here: after a reload the token is not in memory and the
          // HttpOnly cookie authenticates /me (the interceptor adds a Bearer header if we have one)
          const response = await apiClient.get('/api/auth/me')

          if (response.data) {
            set({
              user: response.data,
              isAuthenticated: true
            })
          } else {
            setAuthToken(null)
            set({
              user: null,
              isAuthenticated: false,
              accessToken: null
            })
            delete apiClient.defaults.headers.common['Authorization']
          }
        } catch (error) {
          console.error('Auth check failed:', error)
          setAuthToken(null)
          set({
            user: null,
            isAuthenticated: false,
            accessToken: null
          })
          delete apiClient.defaults.headers.common['Authorization']
        }
      },
    }),
    {
      name: 'auth-storage',
      // Never persist tokens: only the UI's "logged in as" state. Version 1 drops the
      // accessToken/csrfToken that older builds wrote to localStorage.
      version: 1,
      migrate: (persistedState: unknown) => {
        const state = { ...(persistedState as Record<string, unknown> | undefined) }
        delete state.accessToken
        delete state.csrfToken
        return state
      },
      partialize: (state: AuthState) => ({
        user: state.user,
        isAuthenticated: state.isAuthenticated,
      }),
    }
  )
)

// A 401 from our own API (see config/api.ts) logs the user out
setUnauthorizedHandler(() => {
  useAuthStore.getState().logout()
})