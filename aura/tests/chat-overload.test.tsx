import { act, renderHook } from '@testing-library/react'
import { useSession } from 'next-auth/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  parseRetryAfterSeconds,
  readShedSignal,
  shedErrorFor,
  useAuraChat,
} from '../hooks/use-aura-chat'
import { jsonResponse, mockSessionValue } from './helpers/test-utils'

vi.mock('next-auth/react', () => ({ useSession: vi.fn() }))

function shedResponse(status: number, body: Record<string, unknown>, headers: Record<string, string>): Response {
  return jsonResponse(body, status, headers)
}

describe('readShedSignal — capacity shed vs question quota', () => {
  it('recognises an edge 429 overload', async () => {
    const signal = await readShedSignal(
      shedResponse(
        429,
        { detail: 'busy', code: 'EDGE_OVERLOADED', shedBy: 'edge', retryAfter: 5 },
        { 'Retry-After': '5', 'X-Aura-Shed-By': 'edge' },
      ),
    )
    expect(signal).toEqual({ shedBy: 'edge', retryAfterSeconds: 5 })
  })

  it('recognises a backend admission 503 where Retry-After header wins', async () => {
    const signal = await readShedSignal(
      shedResponse(
        503,
        { code: 'ADMISSION_OVERLOADED', shedBy: 'backend', retryAfter: 5 },
        { 'Retry-After': '7', 'X-Aura-Shed-By': 'backend' },
      ),
    )
    expect(signal).toEqual({ shedBy: 'backend', retryAfterSeconds: 7 })
  })

  it('returns null for a real quota 429 so the quota branch still runs', async () => {
    expect(await readShedSignal(new Response('Question limit reached', { status: 429 }))).toBeNull()
  })

  it('returns null for a BFF quota 429 carrying RATE_LIMITED', async () => {
    expect(await readShedSignal(shedResponse(429, { error: 'Question limit reached', code: 'RATE_LIMITED' }, {}))).toBeNull()
  })

  it('falls back to the header alone when the body is not JSON', async () => {
    const signal = await readShedSignal(
      new Response('<html>429</html>', {
        status: 429,
        headers: { 'Retry-After': '5', 'X-Aura-Shed-By': 'edge' },
      }),
    )
    expect(signal).toEqual({ shedBy: 'edge', retryAfterSeconds: 5 })
  })

  it('ignores statuses that are not a shed', async () => {
    expect(await readShedSignal(new Response('', { status: 500 }))).toBeNull()
  })
})

describe('parseRetryAfterSeconds', () => {
  it('reads delta-seconds and HTTP-dates', () => {
    expect(parseRetryAfterSeconds('5')).toBe(5)
    expect(parseRetryAfterSeconds(new Date(Date.now() + 12_000).toUTCString())).toBeGreaterThan(0)
  })

  it.each([
    [null, undefined, 5],
    ['soon', undefined, 5],
    ['-3', undefined, 5],
    [null, 9, 9],
  ])('falls back when missing or invalid (%s, %s -> %i)', (header, fallback, expected) => {
    expect(parseRetryAfterSeconds(header, fallback)).toBe(expected)
  })
})

describe('shedErrorFor', () => {
  it.each([
    ['edge', 5, 'AURA is busy right now — please retry in 5 seconds.'],
    ['backend', 1, 'AURA is busy right now — please retry in 1 second.'],
  ] as const)('produces a retryable, user-safe message for %s (%is)', (shedBy, retryAfterSeconds, expected) => {
    expect(shedErrorFor({ shedBy, retryAfterSeconds }).message).toBe(expected)
  })
})

describe('useAuraChat overload handling', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
    mockSessionValue(useSession, null)
  })

  it.each([
    ['edge 429 overload', 429, { error: 'busy', code: 'EDGE_OVERLOADED', shedBy: 'edge', retryAfter: 5 }, { 'Retry-After': '5', 'X-Aura-Shed-By': 'edge' }],
    ['backend admission 503', 503, { error: 'peak load', code: 'ADMISSION_OVERLOADED', shedBy: 'backend', retryAfter: 5 }, { 'Retry-After': '5', 'X-Aura-Shed-By': 'backend' }],
  ])("does not burn a guest's quota on %s", async (_label, status, body, headers) => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat' ? shedResponse(status, body, headers) : jsonResponse({ token: 'mock-token' }),
    )

    const { result } = renderHook(() => useAuraChat())
    expect(result.current.remainingQuota).toBe(3)

    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(3)
    expect(result.current.errorMessage).toContain('busy')
  })

  it('still pins a guest to 0 on a genuine quota 429', async () => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat'
        ? jsonResponse({ error: 'Question limit reached', code: 'RATE_LIMITED' }, 429)
        : jsonResponse({ token: 'mock-token' }),
    )

    const { result } = renderHook(() => useAuraChat())
    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(0)
    expect(result.current.errorMessage).toContain('Question limit reached')
  })
})
