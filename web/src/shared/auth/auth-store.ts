import { create } from 'zustand'

import { queryClient } from '@/shared/api/query-client'

export type AuthState = {
  token: string | null
  setToken(token: string): void
  clearToken(): void
}

export const useAuthStore = create<AuthState>((set) => ({
  token: null,
  setToken: (token) => set((state) => {
    if (state.token !== token) queryClient.clear()
    return { token }
  }),
  clearToken: () => set(() => {
    queryClient.clear()
    return { token: null }
  }),
}))
