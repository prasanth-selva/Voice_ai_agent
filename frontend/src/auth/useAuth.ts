import { createContext, useContext } from 'react'
import type { Role, User } from '../types'
export type MeResponse = {
  user: User
  customer?: {
    id: string
    default_address: string | null
    landmark: string | null
    preferred_language: string
    do_not_call: boolean
    consent_confirmation_contact: boolean
  }
  technician?: { id: string; display_name?: string; name?: string }
}

type AuthContextValue = {
  user: User | null
  me: MeResponse | null
  loading: boolean
  login: (email: string, password: string) => Promise<User>
  register: (payload: RegisterPayload) => Promise<User>
  logout: () => Promise<void>
  refreshMe: () => Promise<void>
}

export type RegisterPayload = {
  email: string
  password: string
  full_name: string
  phone?: string
  address?: string
  landmark?: string
  preferred_language: 'en' | 'hi' | 'mixed'
}

export const AuthContext = createContext<AuthContextValue | null>(null)

export function homeForRole(role: Role): string {
  if (role === 'admin') return '/admin'
  if (role === 'technician') return '/tech'
  return '/app'
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
