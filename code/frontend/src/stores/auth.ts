import { create } from 'zustand'
import { authStorageKey } from '@/deployment'
import type { Role } from '@/types'
import { accountDisplayName } from '@/accountLabels'

interface AuthState {
  token: string
  role: Role | ''
  displayName: string
  userId: number
  // getters（派生值）
  isAuthenticated: () => boolean
  canReview: () => boolean
  canCreate: () => boolean
  // actions
  setAuth: (token: string, role: Role, displayName: string, userId?: number) => void
  logout: () => void
}

export const useAuthStore = create<AuthState>((set, get) => ({
  token: localStorage.getItem(authStorageKey('token')) || '',
  role: (localStorage.getItem(authStorageKey('role')) as Role) || '',
  displayName: accountDisplayName(localStorage.getItem(authStorageKey('displayName')) || '', localStorage.getItem(authStorageKey('role')) || ''),
  userId: Number(localStorage.getItem(authStorageKey('userId')) || 0),

  isAuthenticated: () => !!get().token,
  canReview: () => get().role === 'reviewer',
  canCreate: () => get().role === 'operator',

  setAuth: (token, role, displayName, userId = 0) => {
    const name = accountDisplayName(displayName, role)
    localStorage.setItem(authStorageKey('token'), token)
    localStorage.setItem(authStorageKey('role'), role)
    localStorage.setItem(authStorageKey('displayName'), name)
    localStorage.setItem(authStorageKey('userId'), String(userId))
    set({ token, role, displayName: name, userId })
  },
  logout: () => {
    localStorage.removeItem(authStorageKey('token'))
    localStorage.removeItem(authStorageKey('role'))
    localStorage.removeItem(authStorageKey('displayName'))
    localStorage.removeItem(authStorageKey('userId'))
    set({ token: '', role: '', displayName: '', userId: 0 })
  },
}))
