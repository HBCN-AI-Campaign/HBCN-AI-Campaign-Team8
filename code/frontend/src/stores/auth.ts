import { create } from 'zustand'
import { authStorageKey } from '@/deployment'
import type { Role } from '@/types'
import { accountDisplayName } from '@/accountLabels'

interface AuthState {
  token: string
  role: Role | ''
  displayName: string
  // getters（派生值）
  isAuthenticated: () => boolean
  canReview: () => boolean
  canCreate: () => boolean
  // actions
  setAuth: (token: string, role: Role, displayName: string) => void
  logout: () => void
}

export const useAuthStore = create<AuthState>((set, get) => ({
  token: localStorage.getItem(authStorageKey('token')) || '',
  role: (localStorage.getItem(authStorageKey('role')) as Role) || '',
  displayName: accountDisplayName(localStorage.getItem(authStorageKey('displayName')) || ''),

  isAuthenticated: () => !!get().token,
  canReview: () => get().role === 'reviewer',
  canCreate: () => get().role === 'operator',

  setAuth: (token, role, displayName) => {
    const name = accountDisplayName(displayName)
    localStorage.setItem(authStorageKey('token'), token)
    localStorage.setItem(authStorageKey('role'), role)
    localStorage.setItem(authStorageKey('displayName'), name)
    set({ token, role, displayName: name })
  },
  logout: () => {
    localStorage.removeItem(authStorageKey('token'))
    localStorage.removeItem(authStorageKey('role'))
    localStorage.removeItem(authStorageKey('displayName'))
    set({ token: '', role: '', displayName: '' })
  },
}))
