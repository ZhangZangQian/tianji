import { afterEach, describe, expect, it, vi } from 'vitest'

describe('authentication store', () => {
  afterEach(() => {
    vi.resetModules()
  })

  it('keeps the bearer token in memory without persisting it', async () => {
    const localStorageWrite = vi.spyOn(Storage.prototype, 'setItem')
    const indexedDbOpen = vi.fn()
    const previousIndexedDb = Object.getOwnPropertyDescriptor(globalThis, 'indexedDB')
    Object.defineProperty(globalThis, 'indexedDB', {
      configurable: true,
      value: { open: indexedDbOpen },
    })

    try {
      const { useAuthStore } = await import('./auth-store')
      const defaultToken = useAuthStore.getState().token

      expect(defaultToken).toBeTruthy()

      useAuthStore.getState().setToken('replacement-token')

      expect(useAuthStore.getState().token).toBe('replacement-token')
      expect(localStorageWrite).not.toHaveBeenCalled()
      expect(window.localStorage).toHaveLength(0)
      expect(window.sessionStorage).toHaveLength(0)
      expect(indexedDbOpen).not.toHaveBeenCalled()

      vi.resetModules()
      const reloaded = await import('./auth-store')
      expect(reloaded.useAuthStore.getState().token).toBe(defaultToken)
    } finally {
      if (previousIndexedDb) {
        Object.defineProperty(globalThis, 'indexedDB', previousIndexedDb)
      } else {
        Reflect.deleteProperty(globalThis, 'indexedDB')
      }
    }
  })

  it('clears the token explicitly', async () => {
    const { useAuthStore } = await import('./auth-store')
    useAuthStore.getState().setToken('secret-token')

    useAuthStore.getState().clearToken()

    expect(useAuthStore.getState().token).toBeNull()
  })

  it('keeps the legacy feature import connected to the shared memory-only store', async () => {
    const legacy = await import('./auth-store')
    const shared = await import('@/shared/auth/auth-store')

    legacy.useAuthStore.getState().setToken('secret-token')
    expect(shared.useAuthStore.getState().token).toBe('secret-token')

    shared.useAuthStore.getState().clearToken()
    expect(legacy.useAuthStore.getState().token).toBeNull()
  })
})
