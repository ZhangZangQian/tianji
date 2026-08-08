import { create } from 'zustand'

import { queryClient } from '@/shared/api/query-client'

const DEFAULT_BEARER_TOKEN =
  'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJ0aWFuamktbG9jYWwiLCJhdWQiOiJ0aWFuamktd29ya2JlbmNoIiwiaWF0IjoxNzg1OTQxMTM0LCJleHAiOjIxMDEzMDExMzQsInN1YiI6Im9wZXJhdG9yLTEiLCJvcmdfaWQiOiIxMDAwMDAwMC0wMDAwLTQwMDAtODAwMC0wMDAwMDAwMDAwMDEiLCJyb2xlcyI6WyJhZG1pbiIsIm9wZXJhdG9yIiwiZW52aXJvbm1lbnQ6KiIsImNsdXN0ZXI6KiIsIm5hbWVzcGFjZToqIl19.Ueomw3PcF_FVBTpzCYjK_M-PXAYkCiGeXqvUtG8wX0w'

export type AuthState = {
  token: string | null
  setToken(token: string): void
  clearToken(): void
}

export const useAuthStore = create<AuthState>((set) => ({
  token: DEFAULT_BEARER_TOKEN,
  setToken: (token) => set((state) => {
    if (state.token !== token) queryClient.clear()
    return { token }
  }),
  clearToken: () => set(() => {
    queryClient.clear()
    return { token: null }
  }),
}))
