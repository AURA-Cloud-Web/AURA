import { act, render, screen } from '@testing-library/react'
import { signIn } from 'next-auth/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { GET } from '../app/api/auth/ready/route'
import LoginPage from '../app/login/page'

let error: string | null = null
vi.mock('next-auth/react', () => ({ signIn: vi.fn(() => Promise.resolve()) }))
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(error ? { error } : {}) }))
vi.mock('@/components/ui/theme-toggle', () => ({ ThemeToggle: () => null }))

const answers = (...ready: boolean[]) =>
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: (ready.length > 1 ? ready.shift() : ready[0]) ? 200 : 503 })))
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

beforeEach(() => {
  vi.useFakeTimers()
  sessionStorage.clear()
  vi.mocked(signIn).mockClear()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('login while the server is starting', () => {
  it('starts the server when the page opens, without a message', async () => {
    error = null
    answers(false, true)
    render(<LoginPage />)
    await pass(5_000)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch).toHaveBeenCalledWith('/api/auth/ready', { cache: 'no-store' })
    expect(screen.queryByRole('status')).toBeNull()
    expect(signIn).not.toHaveBeenCalled()
  })

  it('says that it is starting and signs in again by itself, once', async () => {
    error = 'ServerError'
    answers(false, false, true)
    const first = render(<LoginPage />)
    await pass(1_000)
    expect(screen.getByRole('status').textContent).toContain('AURA is starting')
    expect(screen.queryByText(/Authentication failed/)).toBeNull()
    expect(signIn).not.toHaveBeenCalled()
    await pass(8_000)
    expect(signIn).toHaveBeenCalledTimes(1)

    first.unmount()
    render(<LoginPage />)
    await pass(1_000)
    expect(signIn).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('alert').textContent).toContain('Please try again')
  })

  it('gives up after a few minutes', async () => {
    error = 'ServerError'
    answers(false)
    render(<LoginPage />)
    await pass(190_000)
    expect(screen.getByRole('alert').textContent).toContain('not answering')
    const asked = vi.mocked(fetch).mock.calls.length
    await pass(60_000)
    expect(fetch).toHaveBeenCalledTimes(asked)
  })

  it('keeps the other messages', async () => {
    error = 'NotRegistered'
    answers(true)
    render(<LoginPage />)
    await pass(1_000)
    expect(screen.getByRole('alert').textContent).toContain('not registered')
    expect(signIn).not.toHaveBeenCalled()
  })

  it.each([[200, 200], [502, 503]])('the check answers a backend %i with %i', async (backend, status) => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: backend })))
    expect((await GET()).status).toBe(status)
  })

  it('the check answers 503 when the backend cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new DOMException('timed out', 'TimeoutError') }))
    const response = await GET()
    expect([response.status, await response.json()]).toEqual([503, { ready: false }])
  })
})
