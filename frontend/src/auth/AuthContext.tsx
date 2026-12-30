import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

import { api, getToken, setToken } from '../api/client'
import type { User } from '../types'

import { AuthContext, type MeResponse, type RegisterPayload } from './useAuth'
export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [me, setMe] = useState<MeResponse | null>(null)
  const [loading, setLoading] = useState(true)

  const loadMe = useCallback(async () => {
    if (!getToken()) {
      setUser(null)
      setMe(null)
      setLoading(false)
      return
    }
    try {
      const data = await api<MeResponse>('/auth/me')
      setMe(data)
      setUser(data.user)
    } catch {
      setToken(null)
      setUser(null)
      setMe(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => void loadMe(), 0)
    const onUnauthorized = () => {
      setUser(null)
      setMe(null)
    }
    window.addEventListener('rf:unauthorized', onUnauthorized)
    return () => {
      window.clearTimeout(timer)
      window.removeEventListener('rf:unauthorized', onUnauthorized)
    }
  }, [loadMe])

  const login = useCallback(async (email: string, password: string) => {
    const res = await api<{ access_token: string; user: User }>('/auth/login', {
      method: 'POST',
      body: { email, password },
    })
    setToken(res.access_token)
    setUser(res.user)
    const data = await api<MeResponse>('/auth/me')
    setMe(data)
    return res.user
  }, [])

  const register = useCallback(async (payload: RegisterPayload) => {
    const res = await api<{ access_token?: string; user?: User }>('/auth/register', {
      method: 'POST',
      body: payload,
    })
    if (!res.access_token || !res.user) throw new Error('Please sign in to continue.')
    setToken(res.access_token)
    const data = await api<MeResponse>('/auth/me')
    setMe(data)
    setUser(data.user)
    return data.user
  }, [])

  const logout = useCallback(async () => {
    try {
      await api('/auth/logout', { method: 'POST' })
    } catch {
      // ignore network errors on logout
    }
    setToken(null)
    setUser(null)
    setMe(null)
  }, [])

  const value = useMemo(
    () => ({ user, me, loading, login, register, logout, refreshMe: loadMe }),
    [user, me, loading, login, register, logout, loadMe],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
