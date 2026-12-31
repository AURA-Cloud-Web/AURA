import '@testing-library/jest-dom/vitest'

process.env.INTERNAL_JWT_SECRET = 'mock-secret'
process.env.NEXTAUTH_SECRET = 'mock-secret'
process.env.GOOGLE_CLIENT_ID = 'mock-client'
process.env.GOOGLE_CLIENT_SECRET = 'mock-client'
process.env.INTERNAL_RESOLVE_SECRET = 'mock-secret'

const localStorageMock = (() => {
  let store: Record<string, string> = {}
  return {
    getItem: (key: string) => store[key] ?? null,
    setItem: (key: string, value: string) => { store[key] = value },
    removeItem: (key: string) => { delete store[key] },
    clear: () => { store = {} },
    key: (index: number) => Object.keys(store)[index] ?? null,
    get length() { return Object.keys(store).length },
  }
})()

Object.defineProperty(globalThis, 'localStorage', { value: localStorageMock })
